"""Rate-limited, hidden local workers; completion checkpoints survive CLI exits."""
from __future__ import annotations

import argparse
from contextlib import contextmanager
from datetime import datetime, timezone, timedelta
import json
import os
from pathlib import Path
import sqlite3
import subprocess
import sys
import threading
import time

from . import task_memory
from .subprocess_utils import hidden_windows_subprocess_kwargs, own_python_path
from .state_recovery import in_order

_lock = threading.Lock()
_attempts = {}
_workers = []
INTERVALS = {'index': 600, 'backfill': 3600, 'distill': 3600, 'recall': 60}


def schedule(root, job, *, wait=False):
    """Admission is cheap; cross-process lease and process creation happen off the turn path."""
    key = (str(root), job)
    with _lock:
        now = time.time()
        if now - _attempts.get(key, 0) < INTERVALS[job]:
            return
        _attempts[key] = now
    if wait:
        _launch(Path(root), job)
    else:
        threading.Thread(target=_launch, args=(Path(root), job), daemon=True,
                         name='task-memory-' + job).start()


def _memory_base(root):
    try:
        return task_memory.database_path(root)
    except ValueError:
        # Cue memories also work in folders without Git. Reuse the same
        # maintenance lease/receipt mechanism in that folder's private state.
        return Path(root).resolve() / '.neyvia/learning/workspace.sqlite3'


@in_order(lambda root: (_memory_base(root).with_suffix('.maintenance.sqlite3'), root))  # when each job ran last
@contextmanager
def _state(root):
    path = _memory_base(root).with_suffix('.maintenance.sqlite3')
    path.parent.mkdir(parents=True, exist_ok=True)
    db = sqlite3.connect(path, timeout=.2)
    db.execute('CREATE TABLE IF NOT EXISTS jobs(job TEXT PRIMARY KEY, attempted REAL, finished REAL, status TEXT)')
    try:
        with db:
            yield db
    finally:
        db.close()


def _not_done(root, job):
    """This job was refused or ended before it was done: it may start again, and no other job waits for it."""
    try:
        with _state(root) as db:
            db.execute("UPDATE jobs SET attempted=0,status='stopped' WHERE job=? AND status='running'", (job,))
    except (OSError, ValueError, sqlite3.Error):
        pass  # it counts as running until its time is over, as after a crash


def _once_it_is_off(root, job):
    """Local only starts no program: this job runs once it is turned off."""
    from .local_network_policy import when_turned_off
    done = []

    def again():
        if not done:
            done.append(True)
            with _lock:
                _attempts.pop((str(root), job), None)
            schedule(root, job)
    when_turned_off(f"Learning from past chats ({job}, {root})", again)


def _makes_room(root, job, process):
    """Local only is being turned on. What this job learned so far is kept, and the rest is learned once it is off again."""
    from .local_network_policy import stop_child
    if not stop_child(process):
        return False
    _not_done(root, job)
    _once_it_is_off(root, job)
    return True


def _launch(root, job):
    from .local_network_policy import enabled
    if job != 'recall' and enabled():
        return _once_it_is_off(root, job)
    started = False
    try:
        with _state(root) as db:
            db.execute('BEGIN IMMEDIATE')
            row = db.execute('SELECT attempted FROM jobs WHERE job=?', (job,)).fetchone()
            now = time.time()
            if row and now - row[0] < INTERVALS[job]:
                return
            # One local heavy worker at a time, including across CLI processes.
            busy = db.execute("SELECT 1 FROM jobs WHERE status='running' AND attempted>? LIMIT 1", (now - 7200,)).fetchone()
            if busy:
                return
            db.execute("INSERT INTO jobs VALUES(?,?,0,'running') ON CONFLICT(job) DO UPDATE SET attempted=excluded.attempted,status='running'", (job, now))
        started = True
        if job == 'recall':
            # Reuse this process's warm CPU encoder; the existing lease still
            # serializes maintenance across processes and CLI launches.
            run(root, job)
            return
        env = dict(os.environ)
        env['PYTHONPATH'] = own_python_path()
        process = subprocess.Popen([sys.executable, '-P', '-m', 'grant_agent.task_memory_maintenance',
                                    '--root', str(root), '--job', job], cwd=root, env=env,
                                   stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                                   **hidden_windows_subprocess_kwargs())
        from .local_network_policy import register_idle_child
        register_idle_child(process, kind="Learning from past chats", busy=lambda: False, stop=lambda: _makes_room(root, job, process))
        with _lock:
            _workers[:] = [p for p in _workers if p.poll() is None]
            _workers.append(process)
    except (OSError, ValueError, sqlite3.Error):
        # A failed launch is retryable at the next rate window; never block the caller, nor the learning that runs in the
        # service itself for a job that never began.
        if started and job != 'recall':
            _not_done(root, job)
        return


def run(root, job):
    started = time.time()
    result = {'job': job, 'ok': False}
    try:
        if job == 'recall':
            from .memory_intelligence import maintain
            result['consolidation'] = maintain(root)
        elif job == 'index':
            from .code_map import CodeMap
            result['index'] = CodeMap(root).refresh()
            from .task_memory import renew_search_words
            result['searchWords'] = renew_search_words(root)
        elif job == 'distill':
            from .task_memory_distill import distill
            result['distillation'] = distill(root, max_batches=2)
        else:
            from .task_memory_backfill import Backfill
            with _state(root) as db:
                row = db.execute('SELECT finished FROM jobs WHERE job=?', (job,)).fetchone()
            # Overlap catches append-in-progress sessions and writes around a checkpoint.
            since = datetime.fromtimestamp(row[0], timezone.utc) - timedelta(minutes=5) if row and row[0] else datetime.fromtimestamp(0, timezone.utc)
            backfill = Backfill(root)
            try:
                if backfill.read_by_these_parsers():
                    backfill.since_at = since.timestamp()
                backfill.mine_sessions()
                backfill.deliver()
                result['counts'] = backfill.stats
                if any(s['errors'] for s in backfill.stats.values()):
                    raise ValueError('Session import incomplete')
                backfill.read_by_these_parsers(done=True)
            finally:
                backfill.close()
        result['ok'] = True
    except Exception as exc:
        result['errorType'] = type(exc).__name__
    result['seconds'] = round(time.time() - started, 3)
    with _state(root) as db:
        db.execute('INSERT INTO jobs VALUES(?,?,?,?) ON CONFLICT(job) DO UPDATE SET finished=CASE WHEN excluded.finished>0 THEN excluded.finished ELSE jobs.finished END,status=excluded.status',
                   (job, started, started if result['ok'] else 0, 'ok' if result['ok'] else 'failed'))
    path = _memory_base(root).with_suffix('.' + job + '-receipt.json')
    path.write_text(json.dumps(result, default=dict), encoding='utf-8')
    if job == 'backfill' and result['ok']:
        schedule(root, 'distill', wait=True)  # this process ends here, and a thread of it would end with it
    return result


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--root', type=Path, required=True)
    parser.add_argument('--job', choices=INTERVALS, required=True)
    args = parser.parse_args()
    raise SystemExit(0 if run(args.root, args.job)['ok'] else 1)
