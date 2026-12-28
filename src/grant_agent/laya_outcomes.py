"""Durable app outcome queue: posting is outside the user action's critical path.

``pending`` waits for the service, ``posted`` holds the receipts, ``refused`` what the service would not take, with
its reason. A refusal is final: asking again would get the same answer and block the rows behind it. ``forgotten`` names
what the service still has to drop.

Only ``pending`` holds the text of the case, because the service still has to read it. The others keep a digest.
"""
from pathlib import Path
import http.client
import json
import threading
import urllib.error
import urllib.request

from .durability import atomic_write_json
from .laya_client.contracts import digest

KEEP = 2000  # receipts kept per folder; the lessons themselves live in the service's memory
LONGEST = 1_000_000  # characters; the service takes no longer case
PENDING = 500  # outcomes that wait at most; the oldest go first
DROPPED = {}  # root -> how many had to go since Neyvia started; shown with LAYA's status
FILES = threading.RLock()  # forgetting and delivering change the same files
AWAY = OSError, http.client.HTTPException, ValueError  # what a call to a service that is not there, or stops, can raise
_TIDY = set()  # folders whose older receipts were looked through


def _name(value):
    return digest({key: value[key] for key in ('question', 'state', 'correct', 'evidence')})


def enqueue(root, question, state, correct, evidence, decision_id=None):
    value = {'question': question, 'state': state, 'correct': correct, 'evidence': evidence}
    if len(json.dumps(value)) > LONGEST:
        return {'serviceOutcomeRefused': 'This case is too long for LAYA to learn from.'}
    folder = Path(root) / '.neyvia/laya/outcomes'
    posted = folder / 'posted' / (_name(value) + '.json')
    # The same answer for the same case waits once, however many receipts say it. Two different answers both go out:
    # the service has to see that they contradict each other.
    pending = folder / 'pending' / (digest({key: value[key] for key in ('question', 'state', 'correct')}) + '.json')
    if posted.exists():
        return {'serviceOutcome': json.loads(posted.read_text(encoding='utf-8'))['serviceOutcome']}
    if not pending.exists():
        atomic_write_json(pending, {**value, 'decisionId': decision_id})
        _limit(root, pending.parent)
    return {'serviceOutcomePending': str(pending)}


def _limit(root, pending):
    root = Path(root).resolve()
    DROPPED[root] = DROPPED.get(root, 0) + _trim(pending, PENDING)


def _oldest_first(folder):
    def age(path):
        try:
            return path.stat().st_mtime
        except OSError:  # delivered or removed a moment ago
            return 0
    return sorted((path for path in folder.glob('*') if path.suffix in {'.json', '.unreadable'}), key=age)


def _trim(folder, keep):
    gone = 0
    for old in _oldest_first(folder)[:-keep]:
        try:
            old.unlink(missing_ok=True)
            gone += 1
        except OSError:
            pass  # another program has it open; the next pass tries again
    return gone


def _post(route, payload, root=None):
    """Ask the service; without a payload, only read."""
    from .laya_host import _LOOPBACK, current_key
    from .laya_service import endpoint
    request = urllib.request.Request(endpoint(root) + route, None if payload is None else json.dumps(payload).encode(),
                                     {'Content-Type': 'application/json', 'X-LAYA-Key': current_key(root)})
    with _LOOPBACK.open(request, timeout=3) as response:
        return json.load(response)


def _send(value, path, root):
    """Deliver one outcome. The service recognises a repeat, so sending twice after a lost answer adds nothing. None: the
    outcome was forgotten before the service learned it."""
    from .laya_hooks import SET, SCOPES
    for attempt in (1, 2):
        if not value.get('decisionId'):
            value['decisionId'] = _post('/v1/decide', {'set': SET, 'questions': [value['question']], 'state': value['state'],
                'scope': SCOPES[value['question']], 'client': 'neyvia-outcome-binding'}, root)['decision_id']
            if not value['decisionId']:
                raise OSError('LAYA cannot save anything now')  # a full disk, say: the lesson waits
            with FILES:
                if not _waits(path, value):
                    return None
                atomic_write_json(path, value)
        try:
            return _post('/v1/outcome', {'decision_id': value['decisionId'], 'question': value['question'],
                'correct': value['correct'], 'kind': 'verified_effect', 'evidence': value['evidence']}, root)
        except urllib.error.HTTPError as exc:
            if exc.code != 400 or attempt == 2:
                raise
            value['decisionId'] = None  # the decision may have been pruned, or belong to another memory file


def _waits(path, value):
    """Whether this very outcome still waits. Somebody can forget it, or save another one in its place, while it is sent."""
    try:
        return json.loads(path.read_text(encoding='utf-8'))['evidence'] == value['evidence']
    except (OSError, ValueError, KeyError, TypeError):
        return False


def note(value, sent):
    """What stays of a forgotten outcome until the service has dropped it: which one it is, and no text."""
    from .laya_instant import _mark
    return {'forgotten': True, 'serviceOutcome': sent, **{name: value.get(name) for name in ('decisionId', 'question', 'correct', 'case')},
            'evidence': {'receipt': _mark(value['evidence']['receipt']), 'verifier': value['evidence'].get('verifier'), 'passed': True}}


def note_without_receipt(row):
    """(file name, note) of a forgotten lesson whose receipt is gone: the service holds more lessons than there are receipts.
    It finds the lesson by the checksums of the case."""
    from .laya_hooks import SCOPES, SET
    from .laya_instant import _rule
    from .laya_models import system1
    question = row['domain'].partition(':')[2]
    record = system1('memory').make_record(_rule(row['domain']), row['input'], SCOPES[question], SET)
    known = note({'question': question, 'correct': row['label'], 'case': [record['binding'], record['view_digest']],
                  'evidence': {'receipt': row['source']}}, {})
    return digest(known) + '.json', known


def find(notes, root):
    """Name the service's lesson in the notes that only know the case, with one look for all of them."""
    unnamed = [known for known in notes if known.get('case') and not known.get('serviceOutcome')]
    if unnamed:
        held = {(row['binding'], row['view_digest'], row['correct']): row['outcome_id'] for row in _post('/v1/memory', None, root)['rows']}
        for known in unnamed:
            known['serviceOutcome'] = {'outcome_id': held.get((*known['case'], known['correct']))}


def take_back(known, others, root):
    """Make the service drop what a note() names. Returns whether it had learned it. ``others`` are the lessons that another
    receipt taught too: the service keeps one lesson for the same answer to the same case."""
    if known.get('case') and not known.get('serviceOutcome'):
        raise OSError('LAYA could not be asked for this lesson')  # see find()
    try:
        if not known.get('serviceOutcome') and known.get('decisionId'):
            # The service may have learned it and only its reply was lost. It names the lesson when it hears it again.
            known['serviceOutcome'] = _post('/v1/outcome', {'decision_id': known['decisionId'], 'question': known['question'],
                'correct': known['correct'], 'kind': 'verified_effect', 'evidence': known['evidence']}, root)
        name = (known.get('serviceOutcome') or {}).get('outcome_id')
        if not name or name in others:
            return False
        _post('/v1/revoke', {'outcome_id': name}, root)
        return True
    except urllib.error.HTTPError as exc:
        if exc.code != 400:
            raise
        return False  # the service does not know this lesson any more


def _finish_forgetting(folder, root):
    """Take back what was forgotten while the service could not be reached."""
    with FILES:
        waiting, others = list(folder.glob('forgotten/*.json')), set()
        for path in folder.glob('posted/*.json') if waiting else ():
            try:
                value = json.loads(path.read_text(encoding='utf-8'))
                if not value.get('forgotten'):
                    others.add(value['serviceOutcome']['outcome_id'])
            except (OSError, ValueError, KeyError, TypeError, AttributeError):
                continue
        notes = []
        for path in waiting:
            try:
                notes.append({**json.loads(path.read_text(encoding='utf-8'))})
            except (ValueError, TypeError):
                notes.append({})  # damaged: it names nothing any more
        find(notes, root)
        for path, known in zip(waiting, notes):
            take_back(known, others, root)
            path.unlink(missing_ok=True)


def _without_text(value, name):
    """What is kept once nobody has to read the case any more."""
    evidence = {key: value['evidence'][key] for key in ('receipt', 'verifier') if key in value['evidence']}
    return {'digest': name, **{key: part for key, part in value.items() if key != 'state'}, 'evidence': evidence}


def _file(value, path, folder):
    name = _name(value)
    destination = path.parents[1] / folder / (name + '.json')
    atomic_write_json(destination, _without_text(value, name))
    path.unlink(missing_ok=True)
    _trim(destination.parent, KEEP)


def _tidy(folder):
    """Older versions kept the text of every case, page text included, in the receipts too."""
    for path in [*folder.glob('posted/*.json'), *folder.glob('refused/*.json')]:
        try:
            value = json.loads(path.read_text(encoding='utf-8'))
            if 'state' in value:
                atomic_write_json(path, _without_text(value, path.stem))
        except (OSError, ValueError, KeyError, TypeError):
            continue  # not one of ours, or in use


def flush(root):
    # Bound each pass so a cold/unavailable service cannot starve vote ingestion.
    folder = Path(root) / '.neyvia/laya/outcomes'
    if folder not in _TIDY:
        _TIDY.add(folder)
        _tidy(folder)
        _limit(root, folder / 'pending')
        _trim(folder.parent / 'route-outcomes', KEEP)  # what a finished tool call said about a request; see cl/host.py
    try:
        _finish_forgetting(folder, root)  # first, because the same may have been taught again and wait below
    except AWAY:
        return
    for path in [path for path in _oldest_first(folder / 'pending') if path.suffix == '.json'][:5]:
        try:
            value = json.loads(path.read_text(encoding='utf-8'))
            _name(value)
        except FileNotFoundError:
            continue
        except (ValueError, KeyError, TypeError):
            path.unlink(missing_ok=True)  # damaged: nobody can use it, and it may hold somebody's text
            continue
        try:
            sent = _send(value, path, root)
            with FILES:
                if _waits(path, value):
                    value.pop('serviceError', None)
                    _file({**value, 'serviceOutcome': sent}, path, 'posted')
                    continue
                if sent:  # forgotten while it was on its way: it must not come back, also when the service stops right now
                    atomic_write_json(folder / 'forgotten' / path.name, note(value, sent))
            _finish_forgetting(folder, root)
        except (urllib.error.HTTPError, KeyError) as exc:
            from .laya_service import why
            if isinstance(exc, urllib.error.HTTPError) and exc.code not in {400, 413, 415}:
                return
            value['serviceError'] = why(exc) if isinstance(exc, urllib.error.HTTPError) else f'Unknown question {exc}'
            with FILES:
                if _waits(path, value):
                    _file(value, path, 'refused')
        except AWAY:
            return  # the service is away; everything stays queued
