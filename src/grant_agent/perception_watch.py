"""Bounded hidden-window observations and edge-triggered CL reflexes."""
from __future__ import annotations

from collections import deque
import math
import re
import secrets
import threading
import time

TEXT = {'type': 'string'}
WATCH = {'type': 'string', 'pattern': '^watch-[a-f0-9]{16}$'}
RULES = {'type': 'array', 'maxItems': 8, 'uniqueItems': True,
         'items': {'type': 'string', 'minLength': 1, 'maxLength': 100}}
DEFINITIONS = [
    ('perception.watch', 'Watch an allowed private window or play Stance in a headless browser (layer=game, target=Stance). Read with watch_read.',
     {'layer': {'enum': ['window', 'game']}, 'record': {'type': 'boolean'}, 'target': {'anyOf': [{'type': 'integer', 'minimum': 1}, TEXT]},
      'sessionId': TEXT, 'hz': {'type': 'integer', 'minimum': 1, 'maximum': 60},
      'seconds': {'type': 'number', 'minimum': 1, 'maximum': 120}}, ['layer', 'target']),
    ('perception.watch_read', 'Read cursor-exclusive batches, lost count and installed rules. Coordinates are client pixels.',
     {'watch': WATCH, 'cursor': {'type': 'integer', 'minimum': 0},
      'limit': {'type': 'integer', 'minimum': 1, 'maximum': 60}}, ['watch']),
    ('perception.watch_rules', 'Replace the local rules atomically. An empty list disarms the watch.',
     {'watch': WATCH, 'rules': RULES}, ['watch', 'rules']),
]
_LOCK = threading.RLock()
FRAME_BUDGET_MS = 80


def compile_rule(line):
    from .live_app import agent_key
    bar = re.fullmatch(r'when bar (b[1-9]\d*) < (0(?:\.\d+)?|1(?:\.0+)?) -> key ([a-zA-Z0-9]+)', line)
    if bar and agent_key(bar[3]):
        return 'bar', bar[1], float(bar[2]), agent_key(bar[3])
    blob = re.fullmatch(r'when blob(?: (m[1-9]\d*))? near cent(?:re|er) -> click it', line)
    if blob:
        return 'blob', blob[1], None, None
    raise ValueError('Use when bar b1 < 0.35 -> key 1 or when blob [m1] near centre -> click it')


class Watch:
    def __init__(self, service, session, window, hz, seconds):
        from .live_app import AppLive
        from .live_view import Relay
        from .window_delta import Scene, ChangedText
        self.service, self.session, self.window = service, session, window
        self.hwnd, self.pid = int(window['windowId']), int(window['pid'])
        self.desktop = service.native.isolation()
        self.id = 'watch-' + secrets.token_hex(8)
        self.lock = threading.RLock()
        self.hz, self.seconds = hz, seconds
        self.scene = Scene()
        self.rules = []
        self.compiled = []
        self.automatic = False
        self.latched = set()
        self.revision = self.seq = 0
        self.frames = 0
        self.late_frames = 0
        self.worst_attempt_ms = 0.
        self.size = None
        self.rows = deque(maxlen=240)
        self.relay = Relay(self.id, kind='private-perception')
        self.text = ChangedText(self.ocr_lines)
        self.start = time.monotonic()
        self.deadline = self.start + seconds
        try:
            self.guard()
            self.source = AppLive(self.relay, self.desktop, self.hwnd, watch=self)
            self.timer = threading.Timer(seconds, self.close)
            self.timer.daemon = True
            self.timer.start()
        except BaseException:
            self.close()
            raise

    def close(self):
        with self.lock:
            self.relay.close()
            self.text.stop()

    def guard(self):
        if self.service.stopped.is_set() or self.session['status'] != 'active':
            raise ValueError('CUA session ended')
        if self.session['control'] != 'agent':
            raise ValueError('Owner took control')
        if self.relay.closed or time.monotonic() >= self.deadline:
            raise ValueError('Watch finished')
        # owns also admits parked windows. Only a genuinely separate HDESK qualifies.
        parked = self.desktop.parked
        if (parked and parked.owns(self.hwnd)) or not self.desktop.owns(self.hwnd):
            raise PermissionError('Target must belong to the private agent desktop')
        if not self.service.allowed(self.session, self.window):
            raise PermissionError('Window access revoked')

    def replace(self, rules):
        compiled = [compile_rule(line) for line in rules]
        automatic = False
        if rules:
            self.guard()
            if not self.service.launched_here(self.session, self.window):
                raise PermissionError('Reflex input requires a window launched by this CUA session')
            from .neyvia_cua import external_action
            external = any(external_action('click' if r[0]=='blob' else 'press_key',
                                           {'key': r[3][1] if r[3] else ''}, None, self.window) for r in compiled)
            automatic = self.service.access(self.session)['automatic']
            external = external and not automatic
            decision = self.service.approval(self.session, 'action', 'Run these private-window reflex rules',
                                             tool='perception.watch_rules', external=external,
                                             binding={'window': self.hwnd, 'watch': self.id, 'rules': rules})
            if decision != 'allow':
                raise PermissionError('Reflex approval ' + decision)
            # What the window's controls are, for owner_step: a rule acts without a look of its own.
            snap = self.service.snapshots.get((self.session['id'], str(self.hwnd)))
            if not snap or time.monotonic() - snap['at'] > 5 or self.changed(snap):
                self.service._observe_quietly(self.session, self.window)
        with self.lock:
            if rules:
                self.guard()
            self.revision += 1
            self.rules, self.compiled = list(rules), compiled
            self.automatic = automatic
            self.latched.clear()
            return {'watch': self.id, 'revision': self.revision, 'rules': self.rules}

    def append(self, stamp, lines, kind, captured=None):
        t = round((stamp-self.start)*1000, 2)
        row = {'cursor': self.seq+1, 'tMs': t, 'kind': kind,
               'lines': [f'{line} t={t:.2f}ms' for line in lines]}
        published = time.monotonic()
        row['latencyMs'] = round((published-stamp)*1000, 2)
        if captured is not None:
            row['captureMs'] = round((captured-stamp)*1000, 2)
            row['frameToDeltaMs'] = round((published-captured)*1000, 2)
            self.worst_attempt_ms = max(self.worst_attempt_ms, row['latencyMs'])
            if row['latencyMs'] >= FRAME_BUDGET_MS:
                self.late_frames += 1
                return False
        self.seq += 1
        self.rows.append(row)
        return True

    def ocr_lines(self, stamp, lines):
        with self.lock:
            if not self.relay.closed:
                self.append(stamp, lines, 'ocr')

    def frame(self, width, height, payload, stamp, captured, source):
        import numpy as np
        pixels = np.frombuffer(payload, dtype=np.uint8).reshape(height, width, 4)
        baseline = self.scene.prev, self.scene.tracks, self.scene.serial.copy()
        lines, regions, tracks = self.scene.sample(pixels, stamp)
        with self.lock:
            if self.relay.closed:
                return
            self.size = [width, height]
            if not self.append(stamp, lines, 'frame', captured):
                # The reader never saw this image. Diff and associate against the
                # last delivered scene on the next frame, including newly seen text.
                self.scene.prev, self.scene.tracks, self.scene.serial = baseline
                return
            self.frames += 1
            active = set()
            for index, (kind, wanted, threshold, key) in enumerate(self.compiled):
                for handle, obj in tracks.items():
                    if kind != obj['kind'] or (wanted and wanted != handle):
                        continue
                    x, y = obj['mid']
                    matches = (obj['fill'] < threshold if kind == 'bar' else
                               math.hypot(x-width/2, y-height/2) <= min(width,height)*.12)
                    if matches:
                        edge = (index, handle)
                        active.add(edge)
                        if edge not in self.latched:
                            source.on_input({'revision': self.revision, 'stamp': stamp, 'index': index,
                                             'handle': handle, 'keyPair': key, 'point': (x/width, y/height)})
            self.latched = active
        self.text.submit(pixels, regions, stamp)

    def changed(self, snap):
        """Something happened in this window since its controls were read, so another page may show other buttons."""
        moved = (self.session.get('_moved') or {}).get(self.hwnd, 0)
        return moved >= snap.get('began', snap['at'])  # Windows' clock moves every 16 ms: the same moment counts as after

    def fresh_controls(self):
        """Whether owner_step knows the window well enough to press something in it. After a change the controls are read
        again beside the rules, which go on meanwhile for a few seconds: reading a window takes longer than a frame. A
        game that draws everything itself has no controls to know."""
        from .cua_adaptation import usable
        snap = self.service.snapshots.get((self.session['id'], str(self.hwnd)))
        if snap and not self.changed(snap):
            return True
        recent = bool(snap) and time.monotonic() - snap['at'] < 5
        bare = bool(snap) and not usable(snap['data'].get('elements') or [])
        if not (bare and recent) and not self.__dict__.get('reading'):
            self.reading = True

            def read():
                try:
                    self.service._observe_quietly(self.session, self.window)
                finally:
                    self.reading = False
            threading.Thread(target=read, name='perception-controls', daemon=True).start()
        return recent or bare

    def owner_step(self, event, window, source):
        """The words of the Send, Pay or similar control this reflex would press, else "". Those always ask the person,
        and a rule cannot ask, so it leaves them alone."""
        from .neyvia_cua import owner_control, send_pay_step, wordless_send
        snap = self.service.snapshots.get((self.session['id'], str(self.hwnd))) or {}
        rows = [e for e in (snap.get('data') or {}).get('elements') or [] if isinstance(e, dict)]
        if event['keyPair']:
            return send_pay_step('press_key', {'key': event['keyPair'][1]}, None, rows)
        x, y = event['point']
        places = [tuple(window['bounds'][k] for k in ('x', 'y', 'width', 'height'))]
        try:
            places.append(source._rect())  # the picture is the app's content, without its title bar
        except Exception:  # noqa: BLE001 - the whole window's bounds still place the click
            pass
        for left, top, width, height in places:
            px, py = left + x*width, top + y*height
            under = [e for e in rows if not e.get('offscreen') and (f := e.get('frame')) and
                     f['x'] <= px <= f['x']+f['width'] and f['y'] <= py <= f['y']+f['height']]
            control = min(under, key=lambda e: e['frame']['width']*e['frame']['height'], default=None)
            if control and (send_pay_step('click', {}, control) or owner_control('click', {}, control) or wordless_send('click', control, rows, window)):
                return str(control.get('label') or 'a button without words')
        return ''

    def deliver(self, event, source):
        # Target resolution can involve UIA. Keep capture and cursor reads independent.
        self.service.check_input(self.session, fresh=False)
        w = self.service.target(self.session, {'window_id': self.hwnd, 'pid': self.pid})
        if w.get('processStartTime') != self.window.get('processStartTime'):
            raise ValueError('Target process changed')
        with self.service.lock, self.lock:
            if event['revision'] != self.revision or time.monotonic()-event['stamp'] > .15:
                self.append(time.monotonic(), ['X reflex skipped stale observation or rule edit'], 'input')
                return
            if self.automatic and not self.service.access(self.session)['automatic']:
                raise PermissionError('CUA action policy changed')
            self.guard()
            if (not event['keyPair'] or event['keyPair'][1] in {'Enter', ' '}) and not self.fresh_controls():
                self.append(time.monotonic(), [f"X reflex rule={event['index']+1} {event['handle']} skipped: the window changed and its controls are being read again"], 'input')
                return
            words = self.owner_step(event, w, source)
            if words:
                self.append(time.monotonic(), [f"X reflex rule={event['index']+1} {event['handle']} skipped: {words!r} needs the person's yes"], 'input')
                self.service.record(self.session, 'agent', 'perception.reflex',
                                    {'watch': self.id, 'rule': event['index']+1, 'handle': event['handle']}, status='refused',
                                    text=f'A rule did not press "{words[:80]}": sending and paying always ask you first', window=self.window)
                return
            if event['keyPair']:
                code, key = event['keyPair']
                events = [{'key': {'type': kind, 'code': code, 'key': key}} for kind in ('down', 'up')]
            else:
                x,y = event['point']
                events = [{'pointer': {'type': kind, 'button': 0, 'buttons': buttons, 'x': x, 'y': y}}
                          for kind, buttons in [('down',1), ('up',0)]]
            for part in events:
                source._handle(part)
            self.service.moved(self.session, self.hwnd, 'press_key' if event['keyPair'] else 'click',
                               {'key': event['keyPair'][1] if event['keyPair'] else ''})
            self.append(time.monotonic(), [f"D reflex rule={event['index']+1} {event['handle']} posted"], 'input')
        self.service.record(self.session, 'agent', 'perception.reflex',
                            {'watch': self.id, 'rule': event['index']+1, 'handle': event['handle']},
                            {'effect': 'posted'}, window=self.window)

    def read(self, cursor=0, limit=12):
        with self.lock:
            if cursor > self.seq:
                raise ValueError('Cursor is ahead of this watch')
            rows = [r for r in self.rows if r['cursor'] > cursor][:limit]
            return {'watch': self.id, 'active': not self.relay.closed, 'error': self.relay.error or self.relay.note,
                    'size': self.size, 'frames': self.frames, 'hz': self.hz, 'seconds': self.seconds,
                    'lateFrames': self.late_frames, 'worstAttemptMs': self.worst_attempt_ms,
                    'rules': self.rules, 'revision': self.revision, 'batches': rows,
                    'cursor': rows[-1]['cursor'] if rows else cursor, 'latest': self.seq,
                    'lost': max(0, self.rows[0]['cursor']-cursor-1) if self.rows else 0}


def call(workspace, name, args):
    from .neyvia_cua import NATIVE_CLIENT, canonical_client, service_for
    client = canonical_client(NATIVE_CLIENT.get() or {'chatId': 'native', 'app': 'neyvia'})
    service = service_for(workspace.bus.root)
    from .stance_watch import GameWatch
    owner = (client.get('app'), client.get('chatId'))
    with _LOCK:
        watches = service.__dict__.setdefault('_perception_watches', {})
        if name == 'perception.watch':
            if len(watches) >= 16:
                expired = next((k for k, w in watches.items() if not w.read()['active']), None)
                if expired is None:
                    raise ValueError('Private watch limit reached')
                del watches[expired]
            if args['layer'] == 'game':
                if args['target'] != 'Stance':
                    raise ValueError('The supported game target is Stance')
                watch = GameWatch(owner, workspace.bus.root, args.get('hz', 30), args.get('seconds', 120),
                                  args.get('record', False))
                watches[watch.id] = watch
                return watch.start()
            if args.get('record'):
                raise ValueError('Recording is supported for Stance game watches')
            s = service.session(args, client)
            target = args['target']
            if isinstance(target, str) and not target.isdecimal():
                matches = [w for w in service.refresh(s) if w['title'].casefold() == target.casefold()]
                if len(matches) != 1:
                    raise ValueError('An exact unique allowed window title or HWND is required')
                target = matches[0]['window_id']
            window = service.target(s, {'window_id': int(target)})
            watch = Watch(service, s, window, args.get('hz', 20), args.get('seconds', 10))
            watches[watch.id] = watch
            return watch.read()
        watch = watches.get(args['watch'])
    if not watch:
        raise ValueError('Unknown or expired watch')
    if isinstance(watch, GameWatch):
        if watch.owner != owner:
            raise PermissionError('Watch belongs to another chat')
    else:
        service.session({'sessionId': watch.session['id']}, client)
    if name == 'perception.watch_rules':
        return watch.replace(args['rules'])
    return watch.read(args.get('cursor', 0), args.get('limit', 12))
