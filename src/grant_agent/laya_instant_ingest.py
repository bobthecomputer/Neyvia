"""Provenance-preserving local vote/experience ingestion, outside the query path."""
from __future__ import annotations
import json
import os
from pathlib import Path
import sqlite3
import threading
import time
from .laya_instant import OWNER, input_key, lesson, store, whose
from .runs_root import runs_root

_WORKERS = {}
_LOCK = threading.Lock()
_SEEN = {}  # (root, file) -> (size/mtime stamp, monotonic time to retry a file whose rows failed, or None)
# A file whose rows failed is not imported again every 5 s while it is unchanged (2 Nov: six non-scalar labels in
# c13i.jsonl made the watcher re-import it forever, 766 of 5515 live samples). It is retried when it changes,
# or after this long in case the failure was a missing image or a busy store.
FAILED_RETRY_SECONDS = 300.0
BATCH = 200  # lessons saved at once; between two batches LAYA answers questions
BAD = (OSError, ValueError, KeyError, TypeError, AttributeError, ImportError, RecursionError)  # what a malformed or unreadable row can raise


def experience(root, domain, input, signal, source, user='', value=None, elapsedSeconds=0):
    corrective = {'kept', 'reverted', 'contract-pass', 'contract-fail', 'verifier-pass', 'verifier-fail'}
    personal = {'edit-distance', 'accept-time', 'reask', 'different-route'}
    if signal not in corrective | personal:
        raise ValueError('Unknown experience signal')
    if signal == 'reverted' and not 0 <= elapsedSeconds <= 120:
        return {'learned': False, 'reason': 'outside-undo-window'}
    label = signal in {'kept', 'contract-pass', 'verifier-pass'} if signal in corrective else str(value if value is not None else signal)
    return store(str(root)).learn(domain, input, label, source, user=user,
        layer='corrective' if signal in corrective else 'personal', weight=.35,
        evidence={'signal': signal, 'value': value, 'elapsedSeconds': elapsedSeconds, 'implicit': True})


def rows(value):
    """Identity guesses are retained in their own domain, never quality labels."""
    if isinstance(value, dict) and {'domain', 'input', 'label'} <= value.keys():
        row = {k: v for k, v in value.items() if k in {'domain', 'input', 'label', 'user', 'layer', 'weight', 'evidence'}}
        if isinstance(row['label'], dict):
            label = row['label']
            if 'vote' in label and ('tie' in label or 'abstain' in label):
                # A comparative quality vote belongs to this pair, not to a
                # general claim that a model/author is better in every context.
                vote = label.get('vote')
                abstain, tie = bool(label.get('abstain')), bool(label.get('tie'))
                if (abstain and tie) or (not abstain and not tie and vote not in {'A', 'B'}):
                    raise ValueError('Invalid comparative personal vote')
                if vote in {'A', 'B'}:
                    # The direct vote file puts arm identities in input; C13i's
                    # screenshot export puts them beside the vote in label.
                    arm = row['input'].get(vote, label.get(vote))
                    if arm is None or label.get('winner') != arm:
                        raise ValueError('Vote and declared winner disagree')
                    if vote in row['input'] and vote in label and row['input'][vote] != label[vote]:
                        raise ValueError('Conflicting comparative arm identities')
                yield {**row, 'domain': 'personal-abstention' if abstain else 'personal',
                    'label': 'abstain' if abstain else 'tie' if tie else vote, 'layer': 'personal', 'user': OWNER,
                    'evidence': {'label': label, 'source': value.get('source'), 'at': value.get('at'),
                                 'pairScoped': True, 'motionObserved': False}}
                if value.get('feedback'):
                    yield {'domain': 'personal-guidance', 'input': {'feedback': value['feedback'], 'source': value.get('source')},
                        'label': value['feedback'], 'layer': 'personal', 'user': OWNER,
                        'evidence': {'at': value.get('at'), 'motionObserved': False, 'qualityBound': False}}
                return
            kind = label.get('kind') or ('aspect' if label.get('aspect') or row['input'].get('evidenceKind') == 'reason-only' else None)
            row['domain'] = 'author-identity' if kind == 'identity' else 'personal-guidance' if kind == 'aspect' else 'personal' if row['layer'] == 'personal' else 'retention'
            row['label'] = label['keep'] if label.get('keep') is not None else (label.get('value') or label.get('reason') or kind)
            if isinstance(row['label'], (dict, list)):
                row['label'] = json.dumps(row['label'], sort_keys=True)
            row['evidence'] = {'label': label, 'source': value.get('source'), 'episodeId': value.get('episodeId')}
            if kind == 'aspect':
                row['input'] = {**row['input'], 'aspect': label.get('aspect'), 'guidance': row['label']}
                row['evidence']['qualityBound'] = False
            if kind == 'workflow-retention':
                row['weight'] = min(.35, row.get('weight', 1))
            if row['layer'] == 'personal':
                row['user'] = OWNER
        yield row
    elif isinstance(value, dict) and 'pairId' in value:
        quality = value.get('better')
        label = quality if quality is not None else value.get('pick')
        if label is not None:
            yield {'domain': 'personal' if quality is not None else 'author-identity',
                   'input': {'pairId': value['pairId'], 'run': value.get('run')}, 'label': label,
                   'user': OWNER, 'layer': 'personal', 'evidence': value}
    elif isinstance(value, dict):
        for round in value.get('rounds', []):
            for reason in round.get('reasons', []):
                yield {'domain': 'personal-guidance', 'input': reason, 'label': reason,
                       'user': OWNER, 'layer': 'personal', 'evidence': {'round': round.get('round'), 'qualityBound': False}}
        for vote in value.get('votes', []):
            if vote.get('qualityPreference'):
                yield {'domain': 'personal', 'input': {'pair': vote['pair'], 'round': value.get('round')},
                       'label': vote['qualityPreference'], 'user': OWNER, 'layer': 'personal', 'evidence': vote}
        for name, text in value.get('followup', {}).items():
            yield {'domain': 'personal-guidance', 'input': {'aspect': name, 'round': value.get('round')},
                   'label': text, 'user': OWNER, 'layer': 'personal', 'evidence': {'qualityBound': False}}
    elif isinstance(value, list):
        for row in value:
            yield from rows(row)


def _reason(exc):
    return str(exc)[:200] or type(exc).__name__


def _values(path):
    """The rows of a label file with their numbers. A row nobody can read comes as its error, so the others still count."""
    lines = path.suffix == '.jsonl'
    for number, part in enumerate(path.read_bytes().split(b'\n') if lines else [path.read_bytes()], 1):
        if part.strip():
            try:
                value = json.loads(part)
            except BAD as exc:
                yield number, exc
                continue
            yield from [(number, value)] if lines else enumerate(value if isinstance(value, list) else [value], 1)


def ingest(root, *, changed_only=False):
    """Read this computer's label files. One bad row or file never stops the others."""
    inbox = Path(os.environ.get('NEYVIA_INSTANT_LABELS') or runs_root() / 'laya-labels')
    paths = sorted(inbox.glob('*.jsonl'))
    if os.environ.get('NEYVIA_INSTANT_VOTES'):  # a folder of exported comparison votes
        votes = Path(os.environ['NEYVIA_INSTANT_VOTES'])
        paths = [*sorted((votes / 'votes-export').rglob('*.json')), *sorted((votes / 'r10').glob('*-votes.json')), *paths]
    resolved_root = str(Path(root).resolve())
    result = {'learned': 0, 'existing': 0, 'files': 0, 'errors': []}
    local = store(str(root))
    present = {str(path.resolve()) for path in paths}
    local.import_errors = {source: reason for source, reason in local.import_errors.items() if source in present}
    local.clean()  # now, and not when the next question is waiting
    for path in paths:
        if not path.is_file():
            continue
        result['files'] += 1
        stat = path.stat()
        stamp = (stat.st_size, stat.st_mtime_ns)
        source = str(path.resolve())
        watch_key = (resolved_root, source)
        seen = _SEEN.get(watch_key)
        if changed_only and seen is not None and seen[0] == stamp and (seen[1] is None or time.monotonic() < seen[1]):
            continue
        local.refresh()
        if local.was_forgotten(source):
            continue
        error_count = len(result['errors'])
        try:
            values = list(_values(path))
            file_counts = {'learned': 0, 'existing': 0}
            latest = {}
            for number, value in values:
                try:
                    if isinstance(value, Exception):
                        raise value
                    for row in rows(value):
                        # Two people correcting one input correct the same shared lesson; only personal ones are kept apart.
                        layer = row.get('layer', 'corrective')
                        person = whose(row['domain'], row.get('user')) if layer == 'personal' else ''
                        latest[row['domain'], person, layer, input_key(row['input'])] = number, row
                except BAD as exc:
                    result['errors'].append({'file': str(path), 'row': number, 'reason': _reason(exc)})
            with local.import_batch():
                for _, value in values:
                    if isinstance(value, dict) and isinstance(value.get('input'), dict) and value['input'].get('evidenceKind') == 'reason-only':
                        # Retire a prior import that misclassified free-text
                        # C13 guidance as a categorical visual preference.
                        from .laya_instant import latest_episodes
                        for old in latest_episodes(local.rows):
                            if old.get('source') == source and old.get('domain') == 'personal' and old.get('input') == value['input'] and old.get('split') != 'holdout':
                                local.learn('personal', old['input'], old['label'], old['source'],
                                    user=old['user'], layer=old['layer'], split='holdout',
                                    evidence={'retiredReason': 'guidance-is-not-a-quality-vote'})
            numbered = list(latest.values())
            for start in range(0, len(numbered), BATCH):
                lessons = []
                for number, row in numbered[start:start + BATCH]:
                    # Stable provenance permits replacement and forgetting, independent of file mtime.
                    try:
                        lessons.append(lesson(source=source, split='train', **row))
                    except BAD as exc:
                        result['errors'].append({'file': str(path), 'row': number, 'reason': _reason(exc)})
                with local.import_batch():
                    if local.was_forgotten(source):  # a moment ago, while the rows were read
                        break
                    for row in lessons:
                        file_counts['learned' if local.add(row)['learned'] else 'existing'] += 1
            for key, count in file_counts.items():
                result[key] += count
            # Whole-file read errors (below) retry on the next pass; rows that failed wait for a change or the retry.
            _SEEN[watch_key] = (stamp, None if len(result['errors']) == error_count else time.monotonic() + FAILED_RETRY_SECONDS)
        except (*BAD, sqlite3.Error) as exc:
            result['errors'].append({'file': str(path), 'reason': _reason(exc)})
        local.import_errors.pop(source, None)
        if len(result['errors']) > error_count:
            local.import_errors[source] = result['errors'][-1]['reason']  # shown by status() until the file imports cleanly
    return result


# Finished browser tasks are not lessons. Such a task proves that the caller's words are on the page, not that the goal
# was reached, and only successes were ever saved: LAYA learned to call declined payments and unfinished pages done.
def watch(root):
    key = str(Path(root).resolve())
    with _LOCK:
        if key in _WORKERS:
            return
        stop = threading.Event()
        def worker():
            from .laya_outcomes import flush
            while not stop.is_set():
                for step in (flush, lambda folder: ingest(folder, changed_only=True)):
                    try:
                        step(key)
                    except Exception:  # the next pass tries again; ingest keeps the reason of a bad file for status()
                        pass
                stop.wait(5)
        thread = threading.Thread(target=worker, name='laya-instant-labels', daemon=True)
        _WORKERS[key] = (thread, stop)
        thread.start()
