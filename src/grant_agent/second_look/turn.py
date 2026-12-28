"""The shared broker turn-end seam: coach first, one Second look round, then publish."""
from __future__ import annotations

import threading
import time

from .engine import Capture, check, grade_next, unfinished
from .receipts import bind
from .models import free_commit_mb, START_MB, disk_ready
from .store import Store


def change_summary(facts):
    edits = any(f['category'] == 'edit' and f['status'] == 'completed' for f in facts)
    commands = any(f['category'] == 'command' and f['status'] in {'completed', 'error'} for f in facts)
    return ('It changed files, ran another command and revised the reply.' if edits and commands else
            'It changed files and revised the reply.' if edits else
            'It ran another command and revised the reply.' if commands else 'It revised the reply.')


class Review:
    def __init__(self, root, run, request):
        self.root, self.run = root, run
        self.requests = [request]
        self.enabled = Store(root).settings()['enabled']
        self.capture = Capture()
        self.facts = []
        self.buffer = {}
        self.hidden = set()
        self.internal = False
        self.record = None
        self.spent = False
        self.grade_thread = None
        run.second_look_review = self
        from .sources import human
        if self.enabled and run.data.get('sessionId') and not run.data.get('quiet') and human(request):
            # Normal use supplies the label. This is advisory and never holds up the user's new turn.
            pending = Store(root).pending(run.data['sessionId'])
            if pending:
                self.grade_thread = threading.Thread(target=grade_next, args=(root, run.data['sessionId'], request, pending),
                                                     name='second-look-grade', daemon=True)
                self.grade_thread.start()

    def observe(self, event):
        if not self.enabled:
            return False
        self.run.last_output = time.monotonic()  # Held text is real provider activity for the idle watchdog.
        self.capture.event(event)
        item = event.get('item') or {}
        if event.get('type') == 'item.delta':
            latest = self.capture.items.get(event.get('itemId')) or {}
            if self.enabled and latest.get('kind') == 'assistant':
                self.buffer[latest['id']] = {'type': 'item.updated', 'sessionId': event.get('sessionId'), 'item': latest}
                self.hidden.add(latest['id'])
                return True
        if self.internal and item.get('kind') == 'user':
            self.hidden.add(item.get('id'))
            return True
        # Keep the run alive until the coach/review finish, including when the adapter reports its own stop.
        if event.get('type') == 'run.state' and event.get('state') == 'completed':
            return True
        if self.enabled and item.get('kind') == 'assistant':
            self.buffer[item['id']] = event
            self.hidden.add(item.get('id'))
            return True
        return False

    def next_phase(self):
        if not self.enabled:
            return
        self.facts.extend(self.capture.facts())
        self.capture = Capture()
        self.buffer = {}
        self.internal = True

    def finish(self, continue_session, publish):
        if self.spent or not self.enabled:
            return
        self.spent = True
        run = self.run
        if run.stop_requested or run.terminal:
            return
        coach = unfinished(self.capture, self.requests)
        if coach and run.data.get('sessionId'):
            self.next_phase()
            continue_session(coach)
            run.data['turnCoach'] = {'rounds': 1, 'reason': coach}
        if self.enabled and not (run.stop_requested or run.terminal):
            # Do not spend Second look's only round on an unfinished coach repair.
            if not unfinished(self.capture, self.requests):
                run.second_look_reviewing = True
                run.last_output = time.monotonic()
                try:
                    self.record = check(self.root, session=run.data.get('sessionId') or run.data['runId'], turn_id=run.data['runId'],
                                        requests=self.requests, draft=self.capture.draft(), facts=self.facts + self.capture.facts())
                    item = self.capture.final()
                    if item and self.record:
                        self.record.update(draftItem=item['id'], draftSeq=item.get('seq'), draftAt=item.get('at'))
                except (ValueError, OSError, RuntimeError):
                    self.record = None  # An advisory check failure releases the actual draft, never an empty reply.
                finally:
                    run.second_look_reviewing = False
                    run.last_output = time.monotonic()
                if self.record and self.record.get('fire') and (free_commit_mb() < START_MB or not disk_ready()):
                    self.record.update(fire=False, deferred='memory_floor')
                if self.record and self.record.get('fire') and not Store(self.root).settings()['enabled']:
                    self.record.update(fire=False, deferred='switched_off')
                if self.record and self.record.get('fire') and run.data.get('sessionId') and not (run.stop_requested or run.terminal):
                    self.next_phase()
                    continue_session(self.record['continuation'])
                    final = self.capture.draft()
                    self.record.update(final=final, revised=bool(final and final != self.record['draft']),
                                       repairCompleted=not bool(run.stop_requested or run.terminal),
                                       finalClaims=bind(final, self.facts + self.capture.facts()))
                    unresolved = [c['text'] for c in self.record['finalClaims'] if not c['bound'] and not c['unknown']]
                    self.record['unresolvedClaims'] = unresolved
                    if unresolved:
                        self.record['explanation'] = 'It took a second look, but some claims still have no matching check.'
                    if not final and not (run.stop_requested or run.terminal):
                        run.second_look_error = 'Second look asked the agent to continue, but it stopped without a final reply. The task remains unverified.'
                    if self.record['revised']:
                        self.record['changes'] = change_summary(self.capture.facts())
        final_item = self.capture.final()
        for ident, item in self.capture.items.items():
            if item.get('kind') == 'assistant':
                self.hidden.discard(ident)
        if not self.record and self.internal:
            self.record = {'id': run.data['runId'], 'session': run.data.get('sessionId') or run.data['runId'],
                           'requests': self.requests, 'draft': self.capture.draft(), 'revised': False, 'coachOnly': True}
        if self.record and not self.record.get('skipped'):
            self.record.update(hiddenItems=sorted(str(i) for i in self.hidden if i), finalItem=final_item['id'] if final_item else None,
                               finalSeq=final_item.get('seq') if final_item else None, finalAt=final_item.get('at') if final_item else None)
            Store(self.root).put(self.record)
            run.data['secondLook'] = {k: self.record.get(k) for k in ('id', 'revised', 'explanation', 'fire')}
        for event in self.buffer.values():
            item = event.get('item') or {}
            if self.record and self.record.get('revised') and final_item and item.get('id') == final_item['id']:
                item = {**item, 'data': {**item.get('data', {}), 'secondLook': {k: self.record.get(k) for k in ('id', 'explanation', 'draft', 'final', 'changes', 'unresolvedClaims')}}}
                event = {**event, 'item': item}
            publish(event)
