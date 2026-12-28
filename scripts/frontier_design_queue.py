"""Keep a design round's builds moving with at most N builder chats of this round in Neyvia at once.

python scripts/frontier_design_queue.py proof/design48/round4 --data config/design_bench/round4 --workers 3

Each (brief, arm) without a reading runs frontier_design_bench.py --brief --arm in its own process. A chat that is
still queued or running when its poller's wait ends keeps its place: the same chat is polled again, never replaced
by a new one, so the round never holds more than N chats in the host. Any other failure is reported and left alone.
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path
import random
import subprocess
import sys
import time

REPO = Path(__file__).resolve().parents[1]
BENCH = REPO / 'scripts/frontier_design_bench.py'


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('folder', type=Path)
    parser.add_argument('--data', type=Path, required=True)
    parser.add_argument('--workers', type=int, default=3)
    args = parser.parse_args()
    root, data = args.folder.resolve(), args.data.resolve()
    briefs = [b['id'] for b in json.loads((data / 'briefs.json').read_text(encoding='utf-8'))]
    missing = lambda key, arm: not (root / 'readings' / arm / (key + '.json')).exists()
    live = [(key, arm) for key in briefs for arm in ('plain', 'neyvia') if missing(key, arm) and (root / 'receipts' / arm / (key + '.json')).exists()]
    fresh = [(key, arm) for key in briefs for arm in random.SystemRandom().sample(['plain', 'neyvia'], 2)
             if missing(key, arm) and (key, arm) not in live]
    jobs, active, failed = live + fresh, {}, []
    workers = max(1, min(3, args.workers))
    while jobs or active:
        while jobs and len(active) < workers:
            key, arm = jobs.pop(0)
            log = root / 'logs' / f'{arm}-{key}.log'
            log.parent.mkdir(parents=True, exist_ok=True)
            stream = log.open('a', encoding='utf-8')
            command = [sys.executable, str(BENCH), str(root), '--data', str(data), '--brief', key, '--arm', arm]
            active[(key, arm)] = (subprocess.Popen(command, stdout=stream, stderr=subprocess.STDOUT), stream, log)
            print(time.strftime('%H:%M:%S'), f'polling {arm}/{key} pid={active[(key, arm)][0].pid}', flush=True)
        time.sleep(15)
        for job, (process, stream, log) in list(active.items()):
            if process.poll() is None:
                continue
            stream.close()
            active.pop(job)
            tail = log.read_text(encoding='utf-8', errors='replace')[-600:]
            if not missing(*job):
                print(time.strftime('%H:%M:%S'), f'captured {job[1]}/{job[0]}', flush=True)
            elif 'TimeoutError' in tail and 'remains' in tail:
                jobs.insert(0, job)  # the same chat keeps its place and is polled again
            else:
                failed.append(job)
                print(time.strftime('%H:%M:%S'), f'failed {job[1]}/{job[0]}: {tail.strip().splitlines()[-1][:300]}', flush=True)
    print('Failures: ' + (', '.join(f'{a}/{k}' for k, a in failed) if failed else 'none'), flush=True)


if __name__ == '__main__':
    main()