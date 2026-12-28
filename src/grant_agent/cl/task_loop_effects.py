"""CL effect family for the task loop (task_loop.py): forgetting a preference, recording evidence about a run, importing
Claude Code history, distilling playbooks and judging runs.

The observer never trusts the tool's answer: it opens the loop's own store under the gateway root and checks that the
promised rows are there (the preference is forgotten, the run carries the outcome and a recomputed reward, the imported
runs exist, the distilled rules and playbooks are stored, the judged scores are written). Whether a learned rule or a
judge's score is right is not this adapter's call: the loop's trends and the replay study measure that.
"""
from __future__ import annotations

import json
from pathlib import Path

SUPPORTED = {'neyvia.taskloop.forget', 'neyvia.taskloop.signal', 'neyvia.taskloop.backfill', 'neyvia.taskloop.learn', 'neyvia.taskloop.judge'}
READS = {'neyvia.taskloop.trends', 'neyvia.taskloop.playbook', 'neyvia.taskloop.runs', 'neyvia.taskloop.prefs'}


def readonly(name, args):
    # Reads open the store and summarise; their verbs (trends, playbook, prefs) are not protocol read verbs.
    return True if name in READS else None


def _loop(protocol):
    from ..task_loop import TaskLoop
    return TaskLoop(Path(protocol.gateway.root))


def snapshot_for(protocol, name, args):
    if name not in SUPPORTED:
        return {}
    with _loop(protocol).db() as db:
        return {'runs': db.execute("SELECT COUNT(*) FROM runs").fetchone()[0],
                'signals': db.execute("SELECT COUNT(*) FROM signals").fetchone()[0]}


def _forgotten(db, arguments, value):
    row = db.execute("SELECT status FROM prefs WHERE id=?", (arguments.get('id'),)).fetchone()
    return value.get('forgotten') == arguments.get('id') and row is not None and row['status'] == 'forgotten'


def _signalled(db, arguments, value, previous):
    row = db.execute("SELECT outcome, reward FROM runs WHERE id=?", (arguments.get('runId'),)).fetchone()
    last = db.execute("SELECT run, kind FROM signals ORDER BY id DESC LIMIT 1").fetchone()
    count = db.execute("SELECT COUNT(*) FROM signals").fetchone()[0]
    return (row is not None and row['outcome'] == arguments.get('outcome') == value.get('outcome') and row['reward'] is not None
            and 0 <= row['reward'] <= 1 and count == previous.get('signals', 0) + 1 and last['run'] == arguments.get('runId'))


def _imported(db, value, previous):
    count = db.execute("SELECT COUNT(*) FROM runs").fetchone()[0]
    return count == previous.get('runs', 0) + int(value.get('imported') or 0) and int(value.get('prompts') or 0) >= int(value.get('imported') or 0)


def _learned(db, value):
    for scope, outcome in (value.get('distilled') or {}).items():
        if outcome.get('ok') and outcome.get('rules') is not None and not outcome.get('skipped'):
            row = db.execute("SELECT rules FROM distilled WHERE kind=?", (scope,)).fetchone()
            if row is None or json.loads(row['rules']) != outcome['rules']:
                return False
    for kind, version in (value.get('playbooks') or {}).items():
        if version and db.execute("SELECT 1 FROM playbooks WHERE version=? AND kind=?", (version, kind)).fetchone() is None:
            return False
    return True


def _judged(db, value):
    for item in value.get('judged') or []:
        if 'scores' not in item:
            continue  # a failed judgement leaves the run unjudged; that is reported, not hidden
        row = db.execute("SELECT judged FROM runs WHERE id=?", (item.get('runId'),)).fetchone()
        if row is None or not row['judged'] or json.loads(row['judged']).get('scores') != item['scores']:
            return False
    return True


def checks_for(protocol, name, args):
    if name not in SUPPORTED:
        return []

    def verify(arguments, value, previous):
        if not isinstance(value, dict) or value.get('ok') is not True:
            return False
        try:
            with _loop(protocol).db() as db:
                if name == 'neyvia.taskloop.forget':
                    return _forgotten(db, arguments, value)
                if name == 'neyvia.taskloop.signal':
                    return _signalled(db, arguments, value, previous or {})
                if name == 'neyvia.taskloop.backfill':
                    return _imported(db, value, previous or {})
                if name == 'neyvia.taskloop.learn':
                    return _learned(db, value)
                return _judged(db, value)
        except (KeyError, TypeError, ValueError, OSError):
            return False

    expectation = {
        'neyvia.taskloop.forget': 'The preference row is marked forgotten in the loop store',
        'neyvia.taskloop.signal': 'The run carries the given outcome and a recomputed reward between 0 and 1, with exactly one new signal row for it',
        'neyvia.taskloop.backfill': 'The store holds exactly as many more runs as the import reports',
        'neyvia.taskloop.learn': 'Every distilled scope stores the returned rules and every reported playbook version exists for its kind',
        'neyvia.taskloop.judge': 'Every judged run stores exactly the returned scores',
    }[name]
    return [{'name': 'task-loop-effect', 'observer': True, 'effect': True, 'deferred': False,
             'subjectKey': 'task-loop:' + name.rsplit('.', 1)[1], 'subject': {key: args[key] for key in args if key in ('id', 'runId', 'outcome', 'projects')},
             'observerTool': 'neyvia.taskloop.runs', 'expectation': expectation, 'check': verify}]
