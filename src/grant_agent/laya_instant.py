"""Local episodic learning: lessons take effect at once, with frozen encoders and no training.

Only an exact repeat of an input LAYA was taught is answered. For anything else it hands up and names the lessons that look
most alike, as advice: "not", another order or another number changes what is right, and no likeness of texts shows that.
The file keeps each lesson once: a correction replaces the old lesson and forgetting deletes it.
"""
from __future__ import annotations

from collections import Counter
from contextlib import contextmanager
from functools import lru_cache
import hashlib
import json
import math
import os
import re
from pathlib import Path
import sqlite3
import threading
import time

import numpy as np

OWNER = 'owner'  # the person at this computer
# This person's own taste. Whatever name it is saved under, it belongs to the owner: one person uses this Neyvia, and
# older versions stored everybody's votes under one fixed name.
TASTE = {'personal', 'personal-guidance', 'personal-abstention', 'author-identity'}
KEEP = 5000  # lessons kept per domain and person; weak automatic signals leave first, then the oldest


def canonical(value):
    return json.dumps(value, sort_keys=True, ensure_ascii=False, separators=(',', ':'), allow_nan=False)


def whose(domain, user):
    """Whose lesson this is; the name it was saved under stays in the lesson."""
    return OWNER if domain in TASTE or not user else user


def episode_scope(row):
    person = whose(row['domain'], row['user']) if row['layer'] == 'personal' else ''
    return (row['domain'], person, row['layer'], row['key'], row['source'])


def latest_episodes(rows):
    """Resolve revisions before eligibility; a holdout can retire a train row."""
    latest = {}
    for row in rows:
        latest[episode_scope(row)] = row
    return list(latest.values())


def names_file(text):
    """Whether a text under "image" is meant as a file. "a red/blue car" is a description and stays one."""
    return isinstance(text, str) and bool(os.path.isfile(text) or re.match(r'[\\/]|[A-Za-z]:[\\/]|\w+://', text) or
                                          re.search(r'\.(png|jpe?g|webp|gif|bmp|tiff?|heic|avif|svg)$', text, re.I))


def _content(path):
    if not isinstance(path, (str, Path)) or not os.path.isfile(path):
        raise ValueError(f'LAYA finds no picture at {str(path)[:200]!r}. Name a picture by the full path of its file.')
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def _shown(value, scene=False):
    """The pictures an input names, at any depth, in a fixed order. The nodes of a scene tell what a page says about itself:
    a picture there may be an address on the web, so only one that is a file here counts."""
    if isinstance(value, dict):
        listed, image = value.get('screenshotPaths') or [], value.get('image')
        if not isinstance(listed, list):
            raise ValueError('"screenshotPaths" is a list of file paths.')
        named = [value.get('screenshotPath'), *filter(names_file, image if isinstance(image, list) else [image])]
        for path in [*listed, *(path for path in named if path and path not in listed)]:
            if not scene or isinstance(path, str) and os.path.isfile(path):
                yield path
        for name in sorted(value, key=str):
            yield from _shown(value[name], scene or name == 'nodes')
    elif isinstance(value, (list, tuple)):
        for part in value:
            yield from _shown(part, scene)


def input_key(value):
    """The checksum an exact repeat is found by. Pictures count by their content: a new screenshot often gets the old name."""
    if isinstance(value, dict) and set(value) == {'image'} and not isinstance(value['image'], list):
        value = {'imageSha256': _content(value['image'])}
    elif shown := [_content(path) for path in _shown(value)]:
        value = {**(value if isinstance(value, dict) else {'input': value}), 'imageSha256': shown}
    return hashlib.sha256(canonical(value).encode()).hexdigest()


@lru_cache(maxsize=1)
def encoder():
    """The frozen word table of LAYA's small model. Its identity is stored with every lesson, so lessons survive a
    new head but are never compared across two different tables. NEYVIA_INSTANT_ENCODER may name another folder."""
    from . import laya_models
    if os.environ.get('NEYVIA_INSTANT_ENCODER'):
        directory = Path(os.environ['NEYVIA_INSTANT_ENCODER'])
        checksums = json.loads((directory / 'manifest.json').read_text(encoding='utf-8'))['artifact_sha256']
    else:
        model = laya_models.small_model()
        if model is None:
            raise FileNotFoundError(laya_models.NOT_INSTALLED)
        directory, checksums = laya_models.model_files(model)
    checksums = {name: checksums[name] for name in ('tokenizer.json', 'embedding.npy')}
    for name, expected in checksums.items():
        if hashlib.sha256((directory / name).read_bytes()).hexdigest() != expected:
            raise ValueError('Frozen encoder artifact changed: ' + name)
    identity = hashlib.sha256(canonical(checksums).encode()).hexdigest()
    tokenizer = laya_models.system1('bpe').load_tokenizer(directory / 'tokenizer.json')
    return tokenizer, np.load(directory / 'embedding.npy', mmap_mode='r'), identity


@lru_cache(maxsize=1)
def routing_encoder():
    # Reuse the existing frozen lexical encoder, not its supervised head.
    # Vocabulary/IDF are fixed; a write never fits features on the evaluation set.
    from .laya_curriculum import load
    idf = load('manual-router')['idf']
    return idf, sorted(idf), 'manual-idf:' + hashlib.sha256(canonical(idf).encode()).hexdigest()


NO_PICTURES = ("LAYA cannot compare pictures here, because the optional picture model (CLIP) is not installed. "
               "It still recognises exactly the same picture.")


def _without_digests(value):
    if isinstance(value, dict):  # a digest names the whole input for an exact repeat; as text it is noise
        return {key: part for key, part in value.items() if not str(key).endswith('_digest')}
    return value


def plain(value):
    value = _without_digests(value)
    return value if isinstance(value, str) else canonical(value)


def encode(value, domain=''):
    if domain.startswith('routing'):
        from .laya_curriculum import vector as lexical_vector
        idf, vocabulary, identity = routing_encoder()
        sparse = lexical_vector(value if isinstance(value, str) else canonical(value), idf)
        return np.asarray([sparse.get(t, 0) for t in vocabulary], dtype=np.float32), identity
    if domain == 'outcomes' or domain.startswith('scene:'):
        # Frozen hashing keeps polarity and key/value bindings; averaging word vectors erased both.
        text = re.sub(r' #\d+$', '', value if isinstance(value, str) else canonical(value)).lower()  # a receipt ends with its own number
        # One visible label is compared without its numbers: a price or a page number does not make it another label.
        label = domain.startswith('scene:ui-node')
        words = re.findall(r'[^\W\d]+(?:=[^\W\d]+)?' if label else r'\w+(?:=\w+)?', text)
        features = Counter(words + [' '.join(words[i:i+2]) for i in range(len(words)-1)])
        name = 'receipt-key-value-hash-v1'
        if not label:  # present or absent, not how often: one broken element must show among fifty good ones
            features, name = dict.fromkeys(features, 1), 'receipt-key-value-hash-v3'
        vector = np.zeros(1024, dtype=np.float32)
        for feature, weight in features.items():
            digest = hashlib.sha256(feature.encode()).digest()
            vector[int.from_bytes(digest[:4], 'little') % len(vector)] += weight
        return vector / max(float(np.linalg.norm(vector)), 1e-9), name
    if isinstance(value, dict) and (set(value) == {'image'} and not isinstance(value['image'], list) or value.get('screenshotPath')):
        from .runs_root import runs_root
        try:
            from .taste_vision import embedding, encoder_digest, preload, ASSETS, ENCODING
            stat = (ASSETS / 'clip/vision.onnx').stat()
            preload()
        except (ImportError, OSError) as exc:
            raise FileNotFoundError(NO_PICTURES) from exc
        image_embedding = lambda path: embedding(Path(path), cache_root=Path(os.environ.get('NEYVIA_INSTANT_CACHE') or runs_root() / 'laya-train/vision/embeddings'))
        reader = f'{ENCODING}:{encoder_digest((stat.st_size, stat.st_mtime_ns))}'  # lessons on pictures that were read in another way do not count
        paths = value.get('screenshotPaths') or []
        if len(paths) == 4:
            # C13 blind exports include A/B in both themes. Encode both arms,
            # never attach a pair preference to only the final B screenshot.
            arms = [[p for p in paths if re.search(r'-' + arm + r'-(dark|light)\.[^.]+$', Path(p).name)] for arm in ('A', 'B')]
            if all(len(arm) == 2 for arm in arms):
                means = [np.mean([image_embedding(p) for p in arm], axis=0) for arm in arms]
                difference = np.asarray(means[1] - means[0], dtype=np.float32)
                return difference / max(float(np.linalg.norm(difference)), 1e-9), 'clip-multiview-pair:' + reader
        if len(paths) == 2:
            difference = np.asarray(image_embedding(paths[1]) - image_embedding(paths[0]), dtype=np.float32)
            return difference / max(float(np.linalg.norm(difference)), 1e-9), 'clip-pair:' + reader
        return np.asarray(image_embedding(value.get('image') or value['screenshotPath']), dtype=np.float32), 'clip:' + reader
    text = plain(value)
    if len(text) > 8192:
        raise ValueError('Instant input exceeds 8192 characters')
    tokenizer, table, identity = encoder()
    vector = np.mean(table[tokenizer.encode(text, add_special_tokens=False).ids or [0]], axis=0)
    return vector / max(float(np.linalg.norm(vector)), 1e-9), identity


@lru_cache(maxsize=64)
def _rule(domain):
    """Hook questions use the service's own rules, so both memories refuse the same."""
    place, _, question = domain.partition(':')
    if place not in {'hook', 'verify'}:
        return {}
    from .laya_models import TOOLS
    spec = json.loads((TOOLS / 'question_sets/neyvia.learned.json').read_text(encoding='utf-8'))
    return spec['questions'].get(question, {})


def replayable(domain, input):
    """One opinion of a critic is not a fact, and an input without the fields that identify it is not the same input."""
    rule = _rule(domain)
    needed = rule.get('replay_requires', []) if domain.startswith('hook:') else []
    if needed:
        from .laya_models import system1
        blank = system1('contracts').blank
        if not isinstance(input, dict) or any(blank(input.get(name)) for name in needed):
            return False
    return rule.get('replay', True)


NOT_ENCODED = 'none'
# These ask about one site, page, request or memory. What was said about another one is not even advice.
ONE_CASE = 'hook:', 'verify:', 'triage:', 'memory-relevance:', 'scene:drive:'


def lesson(domain, input, label, source, *, user='', layer='corrective', weight=1, evidence=None, split=None):
    """One checked lesson, ready for Episodes.add. Reading a long text or a picture takes a moment, and nobody waits for it."""
    if not domain or not source or layer not in {'personal', 'corrective'}:
        raise ValueError('A lesson needs a domain, a source, and the layer "personal" or "corrective"')
    if not isinstance(label, (str, bool, int)) or not 0 < weight <= 1:
        raise ValueError('Expected a scalar label and weight in (0,1]')
    # Every new user label has immediate effect. Evaluation holdouts are
    # explicitly assigned by the evaluator, never randomly hidden on write.
    if split is not None and split not in {'train', 'calibration', 'holdout'}:
        raise ValueError('Invalid split')
    # What cannot be saved is refused here, and not together with the good lessons that are saved beside it.
    canonical([domain, input, label, source, user, evidence]).encode()
    key = input_key(input)
    vector, identity = np.zeros(0, dtype=np.float32), NOT_ENCODED
    if not domain.startswith(ONE_CASE):
        try:
            vector, identity = encode(input, domain)
        except (OSError, ValueError):
            pass  # no model for it, or too long to compare: its exact repeat is still answered
    return dict(kind='learn', domain=domain, input=input, key=key, vector=vector, encoder=identity, label=label,
                source=source, user=user, layer=layer, weight=weight,
                evidence=evidence or {}, split=split or 'train', at=time.time())


def nearest(vector, rows):
    """The three lessons nearest to this vector, as (distance, lesson)."""
    rows = [row for row in rows if len(row['vector']) == len(vector)]
    if not rows:
        return []
    distances = np.maximum(0, 1 - np.asarray([row['vector'] for row in rows], dtype=np.float32) @ vector)
    return [(float(distances[i]), rows[i]) for i in np.argsort(distances, kind='stable')[:3]]


def _mark(source):
    source = str(source)
    return source if source.startswith('sha256:') else 'sha256:' + hashlib.sha256(source.encode()).hexdigest()


def _own_copies(row):
    """Folder and name of the files LAYA wrote for this lesson: its copy of a picture, its note of a routed request."""
    named = [row['source'], row['input'].get('image', '') if isinstance(row['input'], dict) else '']
    return {(path.parent.name, path.name) for path in map(Path, map(str, named)) if path.parent.name in {'glance-images', 'route-outcomes'}}


def _forget_outcomes(folder, marks, taught):
    """Delete what laya_outcomes keeps for LAYA's service, and tell the service. ``taught`` are the forgotten lessons the
    service may have learned too. Returns what is left, in plain words."""
    from .laya_outcomes import FILES
    with FILES:
        return _forget_files(folder, marks, taught)


def _forget_files(folder, marks, taught):
    from .durability import atomic_write_json
    from .laya_outcomes import AWAY, _name, find, note, note_without_receipt, take_back
    mine, named, others, left = [], set(), set(), []
    for path in [*folder.glob('*/*.json'), *folder.glob('*/*.unreadable')]:
        try:
            value = json.loads(path.read_text(encoding='utf-8'))
            sent = value.get('serviceOutcome') or {}
            if _mark(value['evidence']['receipt']) in marks:
                named.add(value.get('digest') or 'state' in value and _name(value))
                mine.append((path, value, sent))
            elif not value.get('forgotten'):
                others.add(sent.get('outcome_id'))
        except (ValueError, KeyError, TypeError, AttributeError):
            mine.append((path, {}, {}))  # damaged: nobody can use it, and it may hold this lesson
        except OSError:
            continue  # delivered a moment ago
    notes = [(path, note(value, sent) if value and path.parent.name != 'refused' else {}) for path, value, sent in mine]
    for row in taught:  # the receipts are fewer than the service's lessons, and one name can stand for several cases
        if _name({'question': row['domain'].partition(':')[2], 'state': row['input'], 'correct': row['label'], 'evidence': row['evidence']}) not in named:
            name, known = note_without_receipt(row)
            notes.append((folder / 'forgotten' / name, known))
    try:
        find([known for _, known in notes], folder.parents[2])
    except AWAY:
        pass  # take_back() says so for each of them
    for path, known in notes:
        waiting = False
        try:
            if take_back(known, others, folder.parents[2]):
                left.append("LAYA's service learned it too. It no longer uses it and erases it within two weeks.")
        except AWAY:
            waiting = True
        try:
            if waiting:
                atomic_write_json(folder / 'forgotten' / path.name, known)
                left.append("LAYA's service may have learned it too and cannot be reached now. LAYA removes it there when the service runs again.")
            if not waiting or path.parent.name != 'forgotten':
                path.unlink(missing_ok=True)
        except OSError:
            left.append(f'{path} is in use and could not be deleted.')
    return left


def _forget_recalled(root, ids, lessons):
    """Delete what learning_results keeps of these memory lessons: the lesson before LAYA learned it, and the note of what
    was recalled for the same message. Returns what is left, in plain words."""
    from .learning_results import database
    def message(scope, input):
        return {(scope, canonical(input['turn']))} if isinstance(input, dict) and input.get('turn') else set()
    said = set().union(*(message(row['domain'].partition(':')[2], row['input']) for row in lessons))
    try:
        with database(root) as db:
            if db is None:
                return []
        with database(root, write=True) as db:
            kept = set()
            for name, scope, input in db.execute('SELECT id,scope,input FROM recall_feedback').fetchall():
                (said if name in ids else kept).update(message(scope, json.loads(input)))
            db.executemany('DELETE FROM recall_feedback WHERE id=?', [(name,) for name in ids])
            db.executemany("DELETE FROM decisions WHERE loop='memory' AND scope=? AND question=?", said)
            db.execute('DELETE FROM outcomes WHERE decision_id NOT IN (SELECT id FROM decisions)')
            db.commit()
            db.execute('VACUUM')  # rows deleted earlier, by the learning history itself, still lie in the free pages
            if not db.execute('PRAGMA wal_checkpoint(TRUNCATE)').fetchone()[0]:
                return ['Other memories were recalled for the same message, and their lessons still hold its text.'] if said & kept else []
    except sqlite3.Error:
        pass
    return ['Another program is using .neyvia/learning/results.sqlite3, so the text may still be in that file. Forget it again later.']


def _read_only(path):
    """The address of a database file that is only read. A Windows network folder needs four slashes, and Python writes two."""
    address = path.as_uri()
    return ('file:////' + address[7:] if path.drive.startswith('\\\\') else address) + '?mode=ro'


class Episodes:
    def __init__(self, root):
        self.path = Path(root) / '.neyvia/laya/instant.sqlite'
        self.lock = threading.RLock()
        self.version = None
        self.rows = []         # the lessons in force, oldest first
        self.active = {}       # the same lessons by episode_scope
        self.dead = []         # ids an older version left in the file after replacing or forgetting them
        self.forgotten = set()
        self.observed_stamp = None
        self.pending_import = None
        self.import_errors = {}
        self.not_erased = False  # deleted text is still in the write-ahead file, because another program was reading

    @contextmanager
    def import_batch(self):
        """Atomic archive import; online learn remains one durable write.

        Queries on this instance wait for commit. Staged write receipts explicitly
        say pendingImport and must not be used as label-to-effect latency proof.
        """
        with self.lock:
            if self.pending_import is not None:
                raise ValueError('Nested episode import is not supported')
            self.refresh()
            original = self.active, self.rows
            self.pending_import, self.active, self.rows = {}, dict(self.active), list(self.rows)
            try:
                yield self
                staged = list(self.pending_import.values())
            finally:
                self.active, self.rows = original
                self.pending_import = None
            if staged:
                self._write(staged)

    @contextmanager
    def connect(self, *, read_only=False):
        if read_only:
            db = sqlite3.connect(_read_only(self.path.resolve()), uri=True, timeout=.5)
        else:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            db, deadline = sqlite3.connect(self.path, timeout=5), time.monotonic() + 5
            while True:
                try:
                    db.execute('PRAGMA journal_mode=WAL')
                    db.execute('CREATE TABLE IF NOT EXISTS events (id INTEGER PRIMARY KEY, body TEXT NOT NULL)')
                    break
                except sqlite3.OperationalError as exc:  # two programs create it together; SQLite does not wait for this
                    if 'locked' not in str(exc) or time.monotonic() > deadline:
                        db.close()
                        raise
                    time.sleep(.02)
        try:
            with db:
                yield db
        finally:
            db.close()

    def refresh(self):
        with self.lock:
            if self.pending_import is None:
                self._read()

    def _read(self):
        if not self.path.exists():
            self._start_over()
            return
        paths = (self.path, Path(str(self.path) + '-wal'))
        stamp = []
        for path in paths:
            try:
                stat = path.stat()
                stamp.append((stat.st_size, stat.st_mtime_ns))
            except FileNotFoundError:
                stamp.append(None)
        if stamp == self.observed_stamp:
            return
        with self.connect(read_only=True) as db:
            if not db.execute("SELECT 1 FROM sqlite_master WHERE name='events'").fetchone():
                return  # another program is creating the file right now
            version = db.execute('SELECT max(id) FROM events').fetchone()[0]
            if version == self.version:
                self.observed_stamp = stamp
                return
            if (version or 0) < (self.version or 0):
                self._start_over()  # an older copy of the file was put back
            active, forgotten, dead = dict(self.active), set(self.forgotten), list(self.dead)
            for seq, raw in db.execute('SELECT id,body FROM events WHERE id > ? ORDER BY id', (self.version or 0,)):
                row = json.loads(raw)
                mark = _mark(row['source'])
                if row['kind'] == 'forget':
                    forgotten.add(mark)
                    gone = [scope for scope, old in active.items() if old['_mark'] == mark]
                    dead += [active.pop(scope)['id'] for scope in gone]
                    continue
                if mark in forgotten and not row.get('again') and str(row['source']).endswith(('.json', '.jsonl')):
                    dead.append(seq)  # an older Neyvia was opened in between and read the forgotten label file again
                    continue
                row.update(id=seq, vector=np.asarray(row['vector'], dtype=np.float32), _mark=mark)
                if not isinstance(row.get('evidence'), dict):  # a label file can hold plain text there
                    row['evidence'] = {'note': row.get('evidence')}
                scope = episode_scope(row)
                if scope in active:
                    dead.append(active[scope]['id'])
                active[scope] = row
            self.active, self.rows = active, sorted(active.values(), key=lambda row: row['id'])
            self.version, self.forgotten, self.dead, self.observed_stamp = version, forgotten, dead, stamp

    def _start_over(self):
        self.version = self.observed_stamp = None
        self.active, self.rows, self.dead, self.forgotten = {}, [], [], set()

    def _write(self, rows):
        """Save rows and delete what they replace, and what no longer counts. Returns the id of the last one."""
        seq = None
        replaced = {self.active[scope]['id'] for scope in map(episode_scope, (r for r in rows if r['kind'] == 'learn'))
                    if scope in self.active}
        marks = {row['source'] for row in rows if row['kind'] == 'forget'}
        replaced |= {row['id'] for row in self.rows if row['_mark'] in marks}
        replaced |= self._surplus(rows, replaced)
        leftover = len(self.dead)
        with self.connect() as db:
            db.execute('PRAGMA secure_delete=' + ('OFF' if leftover > 1000 else 'ON'))  # VACUUM below rewrites the file
            for row in rows:
                kept = {name: value for name, value in row.items() if name != 'id' and not name.startswith('_')}
                if row['kind'] == 'learn':
                    kept['vector'] = np.asarray(row['vector'], dtype=float).round(6).tolist()
                seq = db.execute('INSERT INTO events(body) VALUES (?)', (canonical(kept),)).lastrowid
            db.executemany('DELETE FROM events WHERE id=?', ((i,) for i in [*replaced, *self.dead]))
            db.commit()
            if leftover > 1000:  # older versions never deleted anything: one file held 1.5 GB for 400 lessons
                try:
                    db.execute('VACUUM')
                except sqlite3.OperationalError:
                    pass  # another program is reading the file; SQLite reuses the free space instead
            if marks or leftover or self.not_erased:  # the forgotten text must not stay in the write-ahead file
                db.execute('PRAGMA busy_timeout=1000')
                self.not_erased = bool(db.execute('PRAGMA wal_checkpoint(TRUNCATE)').fetchone()[0])
        self.active = {scope: row for scope, row in self.active.items() if row['id'] not in replaced}
        self.dead, self.observed_stamp = [], None
        self.refresh()
        return seq

    def clean(self):
        """Delete what an older version left in the file. The number of a deleted lesson must never be given to a new one:
        another program would think it knows the new one already. So a note that forgets nothing takes the next number."""
        with self.lock:
            self.refresh()
            if self.dead:
                self._write([{'kind': 'forget', 'source': 'sha256:', 'at': time.time()}])

    def _surplus(self, added, replaced):
        """The lessons to drop where a domain grew past KEEP. A tenth of slack avoids doing this on every write."""
        def group(row):
            return episode_scope(row)[:3]
        new = Counter(group(row) for row in added if row['kind'] == 'learn')
        old = {}
        for row in self.rows:
            if group(row) in new and row['id'] not in replaced:
                old.setdefault(group(row), []).append(row)
        surplus = set()
        for name, rows in old.items():
            if len(rows) + new[name] > KEEP * 1.1:
                rows.sort(key=lambda row: (row['weight'] == 1, row['id']))
                surplus |= {row['id'] for row in rows[:len(rows) + new[name] - KEEP]}
        return surplus

    def append(self, row):
        if self.pending_import is None:
            return self._write([row])
        scope = episode_scope(row)
        row = {**row, 'id': -len(self.pending_import) - 1, '_mark': _mark(row['source'])}
        self.pending_import[scope] = self.active[scope] = row
        self.rows.append(row)
        return row['id']

    def add(self, row):
        """Save one lesson(). Returns whether it was new, and its id."""
        with self.lock:
            self.refresh()
            known = self.active.get(episode_scope(row))
            if known and all(canonical(known[name]) == canonical(row[name]) for name in ('label', 'encoder', 'weight', 'split')):
                return {'learned': False, 'episodeId': known['id'], 'reason': 'already-ingested'}
            if self.was_forgotten(row['source']):
                row = {**row, 'again': True}
            seq = self.append(row)
            if self.pending_import is not None:
                return {'learned': True, 'pendingImport': True, 'domain': row['domain'], 'layer': row['layer']}
        return {'learned': True, 'episodeId': seq, 'domain': row['domain'], 'layer': row['layer']}

    def learn(self, *args, **options):
        """Teach one lesson(); it counts from the next question on."""
        started = time.perf_counter()
        result = self.add(lesson(*args, **options))
        if 'episodeId' not in result or not result['learned']:
            return result
        return {**result, 'labelToEffectMs': (time.perf_counter()-started)*1000, 'signal': 'LAYA learned this'}

    def forget(self, *sources):
        """Delete every lesson from these sources and LAYA's copies of it. Only a checksum of a source stays, so a label file
        is not read again. ``erased`` is True only when no copy is left; otherwise ``reason`` says where one is.

        Name many sources in one call, and not while holding ``lock``: the copies are looked up once per call, and that
        takes a moment."""
        marks = {_mark(source) for source in sources}
        if not marks:
            return {'forgotten': 0, 'source': '', 'erased': True}
        with self.lock:
            if self.pending_import is not None:
                raise ValueError('Forgetting cannot be mixed with an archive import')
            self.refresh()
            gone = [row for row in self.rows if row['_mark'] in marks]
            self._write([{'kind': 'forget', 'source': mark, 'at': time.time()} for mark in sorted(marks)])
            left = ['Another program is reading the lessons right now, so the text is still in their file. It goes when '
                    'LAYA saves its next lesson.'] if self.not_erased else []
            copies = set().union(*map(_own_copies, gone))
            copies -= set().union(*map(_own_copies, self.rows)) if copies else set()
            from .laya_hooks import SCOPES
            taught = [row for row in gone if row['domain'].startswith('hook:') and row['domain'][5:] in SCOPES]
            if taught:  # the service keeps one lesson for the same answer to the same case, whoever taught it
                kept = {(row['domain'], row['key'], canonical(row['label'])) for row in self.rows}
                taught = [row for row in taught if (row['domain'], row['key'], canonical(row['label'])) not in kept]
        folder = self.path.parent
        for path in (folder.joinpath(*names) for names in copies):
            try:
                path.unlink(missing_ok=True)
            except OSError:
                left.append(f'{path} is in use and could not be deleted.')
        # A memory lesson has its copy in another file and is never sent to LAYA's service.
        recalled = {source for source in map(str, sources) if source.startswith('recall:')}
        if recalled:
            left += _forget_recalled(folder.parents[1], {source.removeprefix('recall:') for source in recalled}, gone)
        if marks - set(map(_mark, recalled)):
            left += _forget_outcomes(folder / 'outcomes', marks, taught)
        return {'forgotten': len(gone), 'source': ', '.join(map(str, sources)), 'erased': not left,
                **({'reason': ' '.join(dict.fromkeys(left))} if left else {})}

    def was_forgotten(self, source):
        return _mark(source) in self.forgotten

    @staticmethod
    def scores(vector, rows, labels):
        """How the nearest lessons vote, as advice: (share per label, distance of the nearest, how many voted)."""
        near, counted = nearest(vector, rows), Counter()
        for distance, row in near:
            counted[canonical(row['label'])] += row['weight'] * math.exp((near[0][0] - distance) / .1)
        return {canonical(label): round((counted[canonical(label)] + 1 / len(labels)) / (sum(counted.values()) + 1), 12)
                for label in labels} if near else {}, near[0][0] if near else 2.0, len(near)

    def query(self, domain, input, *, user='', labels=None):
        started = time.perf_counter()
        result = {'answer': None, 'confidence': 0, 'escalate': True, 'source': 'laya-instant', 'advisoryOnly': True}
        def done(**values):
            return {**result, **values, 'ms': (time.perf_counter()-started)*1000}
        with self.lock:
            if self.pending_import is not None:
                raise ValueError('Query waits until the archive import is committed')
            self.refresh()
            user = whose(domain, user)  # without a name it is the owner who asks, as it is the owner who teaches
            lessons = [r for r in self.rows if r['domain'] == domain and r['split'] != 'holdout' and
                       (r['layer'] == 'corrective' or whose(domain, r['user']) == user)]
        if not lessons:
            return done(reason='no-episodes')
        key = input_key(input) if replayable(domain, input) else None
        for layer in ('personal', 'corrective'):  # what this person said about it counts before what everybody is told
            # Newest correction supersedes the same source, but independent disagreement is retained.
            exact = [r for r in lessons if r['layer'] == layer and r['key'] == key and r['weight'] == 1]
            said = {}
            for r in exact[::-1]:
                said.setdefault(canonical(r['label']), []).append({'episodeId': r['id'], 'label': r['label'], 'source': r['source']})
            if len(said) > 1:
                return done(reason='Lessons about this disagree. Forget the wrong one by its source, or correct it under its own source.',
                            conflict=True, layer=layer, lessons=[row for rows in said.values() for row in rows[:5]])
            if exact and labels and canonical(exact[-1]['label']) not in map(canonical, labels):
                return done(reason='What LAYA was taught for this is not one of the options.', layer=layer)
            if exact:
                return done(answer=exact[-1]['label'], confidence=1, escalate=False, layer=layer,
                            confidenceKind='explicit-exact-replay', episodeId=exact[-1]['id'])
        if domain.startswith(ONE_CASE):
            return done(reason='LAYA answers this only when exactly the same was asked before.')
        try:
            vector, identity = encode(input, domain)
        except (OSError, ValueError) as exc:  # the message says what is missing or too long
            return done(reason=str(exc))
        # The same input from several sources is one witness.
        others = {(r['key'], canonical(r['label'])): r for r in lessons if r['encoder'] == identity}
        similar = [{'episodeId': r['id'], 'label': r['label'], 'weight': r['weight'], 'source': r['source'], 'distance': round(distance, 4)}
                   for distance, r in nearest(vector, others.values()) if distance < 1]
        return done(reason='LAYA was not taught exactly this.' + (' Lessons that look alike are advice, not an answer.' if similar else ''),
                    similar=similar)

    def status(self):
        with self.lock:
            self.refresh()
            return {'episodes': len(self.rows), 'domains': dict(Counter(r['domain'] for r in self.rows)),
                    'recent': [{k: r[k] for k in ('id', 'domain', 'layer', 'source', 'at', 'label')}
                               for r in self.rows[-5:][::-1]], 'localOnly': True,
                    'importErrors': dict(self.import_errors)}


_stores = lru_cache(maxsize=32)(Episodes)


def store(root):
    return _stores(Path(root).resolve())  # one store per folder, however its path is written


def query(root, domain, input, **kwargs):
    from .laya_host import WARMING_UP, instant_ready
    if not instant_ready() and not domain.startswith('memory-relevance:'):
        # Never load the encoders on a request: until the background warmup finishes, say so.
        return {'answer': None, 'confidence': 0, 'escalate': True, 'available': False, 'warming': True,
                'reason': WARMING_UP, 'source': 'laya-instant'}
    try:
        return store(root).query(domain, input, **kwargs)
    except (OSError, ValueError, ImportError, sqlite3.Error) as exc:
        return {'answer': None, 'confidence': 0, 'escalate': True, 'reason': str(exc), 'source': 'laya-instant'}
