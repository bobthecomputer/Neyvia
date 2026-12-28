"""Durable side-judge steers, delivered at an existing run's safe point without starting another turn."""
from __future__ import annotations

import logging
import re
import sqlite3
import threading
import time
from contextlib import closing

from ..state_recovery import database_address
from .trajectory import digest

log = logging.getLogger('neyvia.judge')


class Delivery:
    def __init__(self, service):
        self.service = service
        self._lock = threading.Lock()
        self._pending = service.store.pending_sessions()
        self._generation = {}
        self._sending = set()
        self._bound = None

    def bind(self, broker):
        if broker is None or broker is self._bound:
            return
        previous, self._bound = self._bound, broker
        if previous is not None:
            previous.remove_event_listener(self._event)
        broker.add_event_listener(self._event)

    def _event(self, event):
        # This listener runs on the broker hot path: membership checks and a daemon dispatch only, never I/O.
        session = event.get('sessionId')
        if not session or session not in self._pending:
            return
        if (event.get('type') == 'run.state' and event.get('state') in {'queued', 'running'} or
                event.get('type') in {'item.added', 'item.updated'}):
            self.schedule(session, event.get('runId'))

    def queue(self, entry):
        known = set()
        for old in self.service.store.entries(run=entry['runId'], raw=True):
            known.update(old.get('steeredFindings') or [])
            known.update(row['signature'] for row in old.get('pendingSteers') or [] if row.get('signature'))
        pending = []
        for finding in entry['findings'][:1]:  # one note per verdict: the most important finding, never a list of orders
            signature = digest([entry['verdict'], re.sub(r'\s+', ' ', finding['nextAction'].casefold())])
            if signature in known:
                continue
            known.add(signature)
            message = ('Reviewer note (advice, not an order): ' + finding['message'] +
                       ' (' + ', '.join(finding['stepIds']) + '). One way to check it: ' + finding['nextAction'] +
                       '. Keep your own plan, approach and tools; if this does not fit the task, ignore it, or contest it '
                       'with neyvia.judge.contest verdictId=' + entry['id'] + '. The reviewer never stops or limits the run.')
            pending.append({'signature': signature, 'state': 'pending', 'message': message,
                            'stepIds': finding['stepIds'], 'sourceRunId': entry['runId'], 'queuedAt': time.time()})
        if not pending:
            return
        updated = self.service.store.mutate(entry['id'], lambda row: row.update(pendingSteers=pending))
        if updated is None:
            return
        session = entry['sessionId']
        revisions = [row for row in self._family(entry['id'], session) if row.get('contestOf') == entry['id'] and row.get('verdict')]
        if revisions:
            self.revise(revisions[-1])
            return  # A contest may have finished before this asynchronous queue writer reached the ledger.
        with self._lock:
            self._pending.add(session)
            self._generation[session] = self._generation.get(session, 0) + 1
        self.schedule(session)
        threading.Thread(target=self.service._emit, args=(updated,), name='judge-delivery-publish', daemon=True).start()

    def _family(self, original, session):
        import json
        with self.service.store.db() as db:
            rows = db.execute("SELECT data FROM entries WHERE session=? AND "
                              "(id=? OR json_extract(data,'$.contestOf')=?) ORDER BY at", (session, original, original)).fetchall()
        return [json.loads(row['data']) for row in rows]

    def revise(self, revision):
        """A successful contest replaces pending advice; its new judgement is already returned to the agent."""
        original, session = revision.get('contestOf'), revision.get('sessionId')
        if not original or not session or not revision.get('verdict'):
            return
        superseded_at = time.time()
        def change(entry):
            for pending in entry.get('pendingSteers') or []:
                if pending.get('state') in {'pending', 'sending'}:
                    pending.update(state='superseded', supersededBy=revision['id'], supersededAt=superseded_at)
        for source in self._family(original, session):
            updated = self.service.store.mutate(source['id'], change)
            if updated:
                threading.Thread(target=self.service._emit, args=(updated,), name='judge-revision-publish', daemon=True).start()
        with self._lock:
            generation = self._generation[session] = self._generation.get(session, 0) + 1
        has_pending = session in self.service.store.pending_sessions()
        with self._lock:
            if self._generation.get(session) == generation:
                self._pending.add(session) if has_pending else self._pending.discard(session)

    def schedule(self, session, run_id=None):
        with self._lock:
            if session not in self._pending or session in self._sending:
                return
            self._sending.add(session)
        def deliver():
            try:
                self._drain(session, run_id)
            except Exception:
                log.info('Judge steer remains pending; agent continues', exc_info=True)
            finally:
                with self._lock:
                    self._sending.discard(session)
        threading.Thread(target=deliver, name='judge-safe-point-steer', daemon=True).start()

    def _active(self, session, requested):
        broker = self._bound
        if broker is None:
            return None
        with broker._lock:
            selected = broker._live.get(requested) if requested else None
            if selected is None or selected.data.get('sessionId') != session or selected.terminal:
                selected = next((run for run in broker._live.values() if run.data.get('sessionId') == session and not run.terminal), None)
            if selected and selected.data.get('state') in {'queued', 'running'}:
                return selected.data['runId']
        return None

    def _acknowledged(self, session, message):
        """Recover an existing broker acknowledgement after a crash between steer delivery and ledger update."""
        from ..connected_sessions.authors import _path, _hash
        path = _path(self.service.root)
        if not path.exists():
            return None
        with closing(sqlite3.connect(database_address(path), uri=True, timeout=.2)) as db:
            db.row_factory = sqlite3.Row
            try:
                row = db.execute("SELECT run_id,delivered,item_id FROM authors WHERE session_id=? AND text_hash=? "
                                 "AND author='overseer' AND sender_channel='trajectory-judge' "
                                 "AND (delivered IS NOT NULL OR item_id IS NOT NULL) ORDER BY sent DESC LIMIT 1",
                                 (session, _hash(message))).fetchone()
            except sqlite3.OperationalError as exc:
                if 'no such table' in str(exc):
                    return None
                raise
        return dict(row) if row else None

    def _update(self, entry_id, signature, **values):
        def change(entry):
            for row in entry.get('pendingSteers') or []:
                if row.get('signature') == signature:
                    if row.get('state') == 'superseded' and values.get('state') == 'delivered':
                        row.update({key: value for key, value in values.items() if key != 'state'})
                        row['acknowledgedAfterSupersession'] = True
                    else:
                        row.update(values)
            if values.get('state') == 'delivered' and signature not in entry.get('steeredFindings', []):
                entry.setdefault('steeredFindings', []).append(signature)
        updated = self.service.store.mutate(entry_id, change)
        if updated:
            threading.Thread(target=self.service._emit, args=(updated,), name='judge-delivery-publish', daemon=True).start()
        return updated

    def _drain(self, session, requested):
        if not self.service.settings(session)['enabled']:
            return
        target = self._active(session, requested)
        if target is None:
            return  # At turn end it remains durable until the next real run; never launch or resume one.
        with self._lock:
            generation = self._generation.get(session, 0)
        entries = self.service.store.entries(session=session, raw=True)
        for entry in entries:
            for pending in entry.get('pendingSteers') or []:
                if pending.get('state') != 'pending':
                    continue
                current = self.service.store.entry(entry['id']) or {}
                if not any(row.get('signature') == pending['signature'] and row.get('state') == 'pending'
                           for row in current.get('pendingSteers') or []):
                    continue
                if self._active(session, target) != target:
                    return
                signature = pending['signature']
                acknowledged = self._acknowledged(session, pending['message'])
                if acknowledged:
                    self._update(entry['id'], signature, state='delivered', deliveryRunId=acknowledged['run_id'],
                                 deliveredAt=acknowledged.get('delivered'), acknowledgementRecovered=True)
                    continue
                attempted = self._update(entry['id'], signature, attemptedAt=time.time(), attemptTargetRunId=target) or {}
                if not any(row.get('signature') == signature and row.get('state') == 'pending'
                           for row in attempted.get('pendingSteers') or []):
                    continue
                from ..connected_sessions.authors import automation
                try:
                    result = self._bound.steer(target, pending['message'], sender=automation('trajectory-judge'))
                except Exception as exc:
                    self._update(entry['id'], signature, lastError=str(exc)[:240])
                    return
                self._update(entry['id'], signature, state='delivered', deliveryRunId=target,
                             deliveredAt=time.time(), acknowledgement=result.get('lastSteer'))
        still_pending = any(row.get('state') == 'pending' for entry in self.service.store.entries(session=session, raw=True)
                            for row in entry.get('pendingSteers') or [])
        if not still_pending:
            with self._lock:
                if self._generation.get(session, 0) == generation:
                    self._pending.discard(session)
