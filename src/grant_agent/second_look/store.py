"""Private, local Second look state. No transcript text belongs in a manual or telemetry."""
from __future__ import annotations

import hashlib
import json
import sqlite3
import time
import uuid
from contextlib import contextmanager
from pathlib import Path
from datetime import datetime

from ..kept_databases import database
from ..state_recovery import in_order


_made: set[str] = set()  # ledgers whose tables this process has made


def identity(text: str) -> str:
    return hashlib.sha256(text.encode('utf-8')).hexdigest()[:24]


def profile_cl(patterns, *, references=True):
    lines = ['CL 1', 'L second-look.profile v1']
    for p in patterns:
        refs = '; '.join(str(e['session'])+'@'+str(e['timestamp']) for e in p.get('evidence', [])[-6:]) if references else 'observed corrections'
        lines.append('M second-look.'+p['id']+' '+json.dumps(p['rule'])+' src:'+json.dumps(refs)+' state:confirmed -- count:'+str(p['count']))
    return '\n'.join(lines)+'\n'


class Store:
    def __init__(self, root):
        self.root = Path(root)
        self.folder = self.root / '.neyvia' / 'second-look'
        self.folder.mkdir(parents=True, exist_ok=True)
        self.path = self.folder / 'ledger.sqlite3'
        if str(self.path) in _made and self.path.is_file():
            return  # every opened chat makes a Store; its tables only need making once a process
        with self.db() as db:
            db.executescript('''
                CREATE TABLE IF NOT EXISTS settings (key TEXT PRIMARY KEY, value TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS turns (id TEXT PRIMARY KEY, session TEXT NOT NULL,
                    at REAL NOT NULL, data TEXT NOT NULL, graded INTEGER NOT NULL DEFAULT 0);
                CREATE INDEX IF NOT EXISTS turns_session ON turns(session,at);
                CREATE TABLE IF NOT EXISTS patterns (id TEXT PRIMARY KEY, data TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS pairs (id TEXT PRIMARY KEY, data TEXT NOT NULL);
            ''')
        _made.add(str(self.path))

    def _made_new(self):
        _made.discard(str(self.path))
        self.__init__(self.root)

    @in_order(lambda self: (self.path, self.root), 'What Second look learned from your corrections was damaged. What could still be read is kept. '
              'Look in Settings whether Second look is still on.', after=_made_new)
    @contextmanager
    def db(self):
        def opened(**options):
            db = sqlite3.connect(self.path, timeout=10, **options)
            db.row_factory = sqlite3.Row
            return db

        with database(self.path, opened) as db:
            yield db
            db.commit()

    def settings(self):
        with self.db() as db:
            values = {r['key']: json.loads(r['value']) for r in db.execute('SELECT * FROM settings')}
        return {'enabled': False, 'validated': False, 'threshold': .70,
                'model': 'claude-haiku-4-5-20251001', 'modelTimeout': 8, 'mode': 'full', **values}

    def configure(self, **values):
        if set(values) - {'enabled', 'threshold', 'model', 'validated', 'modelTimeout', 'mode'}:
            raise ValueError('Unknown Second look setting')
        if 'mode' in values and values['mode'] not in {'full', 'receipts_only'}:
            raise ValueError('Unknown Second look mode')
        if 'enabled' in values and type(values['enabled']) is not bool:
            raise ValueError('enabled must be boolean')
        with self.db() as db:
            for key, value in values.items():
                db.execute('INSERT OR REPLACE INTO settings VALUES (?,?)', (key, json.dumps(value)))
            if values.get('enabled') is False:
                db.execute("UPDATE turns SET graded=1,data=json_set(data,'$.abandonedReason','switched_off') WHERE graded=0")
        return self.settings()

    def put(self, turn):
        with self.db() as db:
            db.execute('INSERT INTO turns(id,session,at,data) VALUES (?,?,?,?) ON CONFLICT(id) DO UPDATE SET data=excluded.data',
                       (turn['id'], turn['session'], turn.get('at', time.time()), json.dumps(turn, ensure_ascii=False)))

    def pending(self, session):
        with self.db() as db:
            row = db.execute('SELECT data,graded FROM turns WHERE session=? ORDER BY at DESC LIMIT 1', (session,)).fetchone()
        return json.loads(row['data']) if row and not row['graded'] else None

    def turn(self, turn_id):
        with self.db() as db:
            row = db.execute('SELECT data FROM turns WHERE id=?', (turn_id,)).fetchone()
        return json.loads(row['data']) if row else None

    def grade(self, turn, grade):
        turn = {**turn, 'grade': grade}
        with self.db() as db:
            changed = db.execute('UPDATE turns SET data=?,graded=1 WHERE id=? AND graded=0', (json.dumps(turn, ensure_ascii=False), turn['id'])).rowcount
        if not changed:
            return False
        # Only non-intervened predictions have an observable counterfactual. Never call a successful repair a false alarm.
        with self.db() as db:
            rows = [json.loads(r['sample']) for r in db.execute("SELECT json_object('grade',json_extract(data,'$.grade'),'prediction',json_extract(data,'$.prediction'),'revised',json_extract(data,'$.revised')) AS sample FROM turns WHERE graded=1 ORDER BY at DESC LIMIT 200")]
        eligible = [r for r in rows if not r.get('revised') and (r.get('grade') or {}).get('outcome') in {'hit', 'miss', 'false_alarm', 'clear'}]
        alarms = [r for r in eligible if (r.get('prediction') or {}).get('objection')]
        if len(eligible) >= 20 and len(alarms) >= 5:
            current = self.settings()['threshold']
            def cost(threshold):
                false_alarms = misses = 0
                for row in eligible:
                    p = row.get('prediction') or {}
                    fires = p.get('objection') is True and p.get('confidence', 0) >= threshold
                    correction = row['grade']['outcome'] in {'hit', 'miss'}
                    false_alarms += fires and not correction
                    misses += correction and not fires
                return (2*false_alarms + misses, abs(threshold-current), -threshold)
            self.configure(threshold=min((.60, .65, .70, .75, .80, .85, .90, .95), key=cost))
        return True

    def patterns(self):
        with self.db() as db:
            return [json.loads(r['data']) for r in db.execute('SELECT data FROM patterns ORDER BY id')]

    def install_research_profile(self, patterns, pairs):
        """Only a new, disabled study may install a frozen profile; never erase real online grades."""
        if self.settings()['enabled']:
            return False
        with self.db() as db:
            if db.execute('SELECT count(*) FROM turns WHERE graded=1').fetchone()[0]:
                return False
            if db.execute('SELECT count(*) FROM pairs').fetchone()[0]:
                backup_path = self.folder/('profile-backup-'+uuid.uuid4().hex+'.sqlite3')
                with sqlite3.connect(backup_path) as backup:
                    db.backup(backup)
            db.execute('DELETE FROM patterns')
            db.execute('DELETE FROM pairs')
            db.executemany('INSERT INTO patterns VALUES (?,?)', [(p['id'], json.dumps(p, ensure_ascii=False)) for p in patterns])
            db.executemany('INSERT INTO pairs VALUES (?,?)', [(p['id'], json.dumps(p, ensure_ascii=False)) for p in pairs])
        return True

    def learn(self, pair, pattern):
        """Only observed corrections, never model predictions, reach the profile."""
        if not pair.get('confirmed'):
            return False
        with self.db() as db:
            db.execute('INSERT OR IGNORE INTO pairs VALUES (?,?)', (pair['id'], json.dumps(pair, ensure_ascii=False)))
            previous = db.execute('SELECT data FROM patterns WHERE id=?', (pattern['id'],)).fetchone()
            previous = json.loads(previous['data']) if previous else None
            rows = [json.loads(r['sample']) for r in db.execute("SELECT json_object('session',json_extract(data,'$.session'),'timestamp',json_extract(data,'$.timestamp'),'id',id,'pattern',json_extract(data,'$.pattern')) AS sample FROM pairs WHERE json_extract(data,'$.pattern')=?", (pattern['id'],))]
            evidence = [{'session': r['session'], 'timestamp': r['timestamp'], 'id': r['id']} for r in rows if r['pattern'] == pattern['id']]
            if previous and previous.get('distilled'):
                if pair.get('patternMatch') is False:
                    return False  # Retain the real correction, but do not claim it supports an inapplicable rule.
                evidence = list(previous['evidence'])
                if not any(e['id'] == pair['id'] for e in evidence):
                    evidence.append({'session': pair['session'], 'timestamp': pair['timestamp'], 'id': pair['id']})
                pattern = {**previous, 'categoryObservations': len(rows)}
            if len(evidence) < 2 and not pair.get('feedbackMemory'):
                return False
            db.execute('INSERT OR REPLACE INTO patterns VALUES (?,?)', (pattern['id'], json.dumps({**pattern, 'count': len(evidence), 'evidence': evidence})))
        temp = self.folder/('profile-'+uuid.uuid4().hex+'.tmp')
        temp.write_text(profile_cl(self.patterns()), encoding='utf-8')
        temp.replace(self.folder/'profile.cl')
        return True

    def merge_profile(self, patterns, pairs):
        """Install newly distilled, anchored rules without removing online turns or observations."""
        confirmed = {p['id']: p for p in pairs if p.get('confirmed')}
        for pattern in patterns:
            anchors = {e['id'] for e in pattern.get('evidence', [])}
            if not anchors <= confirmed.keys() or not (len(anchors) >= 2 or any(confirmed[e].get('feedbackMemory') for e in anchors)):
                raise ValueError('Profile rule has no confirmed repeated evidence')
        with self.db() as db:
            db.executemany('INSERT OR IGNORE INTO pairs VALUES (?,?)', [(p['id'], json.dumps(p, ensure_ascii=False)) for p in confirmed.values()])
            db.executemany('INSERT OR REPLACE INTO patterns VALUES (?,?)', [(p['id'], json.dumps(p, ensure_ascii=False)) for p in patterns])
        temp = self.folder/('profile-'+uuid.uuid4().hex+'.tmp')
        temp.write_text(profile_cl(self.patterns()), encoding='utf-8')
        temp.replace(self.folder/'profile.cl')
        return True

    def summary(self):
        with self.db() as db:
            totals = db.execute("SELECT COALESCE(SUM(json_extract(data,'$.prediction.route.available')=1),0) AS predictions, COALESCE(SUM(json_extract(data,'$.revised')=1),0) AS revisions, SUM(graded) AS graded FROM turns").fetchone()
            grades = {r['outcome']: r['n'] for r in db.execute("SELECT json_extract(data,'$.grade.outcome') AS outcome, COUNT(*) AS n FROM turns WHERE graded=1 GROUP BY outcome")}
        counts = {k: grades.get(k, 0) for k in ('hit', 'miss', 'false_alarm', 'clear', 'resolved_after_revision', 'repair_failed', 'uncertain')}
        return {**self.settings(), 'predictions': totals['predictions'],
                'revisions': totals['revisions'], 'graded': totals['graded'] or 0,
                'patterns': len(self.patterns()), **counts}

    def decorate(self, session, items, hidden=()):
        with self.db() as db:
            rows = [json.loads(r['data']) for r in db.execute('SELECT data FROM turns WHERE session=? ORDER BY at DESC LIMIT 100', (session,))]
        hidden = set(hidden)
        extras = {}
        for row in rows:
            hidden.update(row.get('hiddenItems', []))
            if row.get('revised') and row.get('finalItem'):
                extras[row['finalItem']] = {k: row.get(k) for k in ('id', 'explanation', 'draft', 'final', 'changes', 'unresolvedClaims')}
        result = []
        def same_time(item, stamp):
            try:
                return abs((datetime.fromisoformat(str(item.get('at')).replace('Z', '+00:00'))-
                            datetime.fromisoformat(str(stamp).replace('Z', '+00:00'))).total_seconds()) <= 2
            except (ValueError, TypeError):
                return False
        for item in items:
            text = str((item.get('data') or {}).get('text') or '')
            matched = next((row for row in rows if row.get('revised') and item.get('kind') == 'assistant' and text == row.get('final') and
                            ((row.get('finalSeq') is not None and item.get('seq') == row['finalSeq']) or
                             (not row.get('finalItem') and same_time(item, row.get('finalAt'))))), None)
            if matched:
                item = {**item, 'data': {**item.get('data', {}), 'secondLook': {k: matched.get(k) for k in ('id', 'explanation', 'draft', 'final', 'changes', 'unresolvedClaims')}}}
            if item.get('kind') == 'assistant' and any(row.get('revised') and text == row.get('draft') and text != row.get('final') and
                    ((row.get('draftSeq') is not None and item.get('seq') == row['draftSeq']) or
                     (not row.get('draftItem') and same_time(item, row.get('draftAt')))) for row in rows):
                continue
            if item.get('id') in hidden or (item.get('kind') == 'user' and text.startswith(('CL 1\nL second-look', 'CL 1\nL turn-coach'))):
                continue
            if item.get('id') in extras:
                item = {**item, 'data': {**item.get('data', {}), 'secondLook': extras[item['id']]}}
            result.append(item)
        return result
