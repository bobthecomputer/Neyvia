"""Frozen paraphrases, phase-blind Sol judging, and private A/B receipts.

Run --phase before before changing/distilling the store; then --phase after.
No literal chat text is embedded in this module.
"""
from __future__ import annotations

import argparse
from contextlib import contextmanager
from functools import lru_cache
import hashlib
import json
from pathlib import Path
import random
import statistics
import sys
import time
import types
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))

from grant_agent.task_memory_distill import json_call, object_schema, TEXT

ASKS = (
    ('harness', 'Raise agent harness effectiveness roughly tenfold using the recent audit and measured bottlenecks.'),
    ('harness', 'Repair harness continuation and trustworthy completion; retain the latest benchmark decisions.'),
    ('ui', 'Finish the product interface across the full set of workspace modes.'),
    ('ui', 'Polish the remaining frontend surfaces and prove the intended screen journeys.'),
    ('chat', 'Repair connected chat streaming, session continuity, and message delivery.'),
    ('chat', 'Make resumed Codex conversations preserve their context and identity.'),
    ('trailers', 'Finish the cinematic launch trailer pipeline with real render and review evidence.'),
    ('mods', 'Bring the Claude Code plugin tools and manuals into parity with native tools.'),
    ('mods', 'Verify that installed agent mods expose the current CL actions correctly.'),
    ('laya', 'Improve LAYA local visual observation and its verification receipts.'),
    ('laya', 'Make efficiency research reproducible with methods, models, uncertainty, costs and failure receipts, keeping LAYA inexpensive on ordinary PCs.'),
    ('coach', 'Improve coach continuation guidance and measure its benefit on repository tasks.'),
    ('memory', 'Help agents resume earlier task work with distilled decisions and precise source locations.'),
    ('memory', 'Fix task memory retrieval across worktrees and paraphrased requests.'),
    ('release', 'Prepare the next candidate with a fast build, preview and focused live verification, retaining a rollback route.'),
)


@contextmanager
def frozen_t4(root, database, revision):
    """Replay the original pure briefing against its saved store and source snapshot.

    No checkout, source mutation, service, refresh, or historical private file read.
    Dependencies unchanged by T4b (tokens, recall, code_map) stay in this checkout.
    """
    from grant_agent import task_memory as current
    from grant_agent.code_map import extract_symbols
    modules = []
    for name in ('task_memory', 'task_briefing'):
        relative = 'src/grant_agent/' + name + '.py'
        source = current._git(root, 'show', revision + ':' + relative).decode('utf-8')
        module = types.ModuleType('grant_agent._frozen_' + name)
        module.__package__ = 'grant_agent'
        module.__file__ = str(root / relative)
        exec(compile(source, module.__file__, 'exec'), module.__dict__)
        modules.append(module)
    memory, brief = modules
    brief.task_memory = memory
    memory.database_path = lambda root=None: database.resolve()

    @lru_cache(maxsize=64)
    def old_symbols(path, mtime, ctime, size, digest):
        relative = Path(path).resolve().relative_to(root.resolve()).as_posix()
        if current._private_path(relative):
            return {}
        data = current._git(root, 'show', revision + ':' + relative, check=False)
        if not data:
            return {}
        if hashlib.sha256(data).hexdigest() == digest:
            return None
        return {r['name']: r for r in extract_symbols(path, data.decode('utf-8-sig'))}

    brief._current_symbols = old_symbols
    with patch.object(current, 'database_path', return_value=database.resolve()):
        yield brief


def capture(root, engine=None):
    from grant_agent import task_briefing as brief
    from grant_agent.cl.tokens import count_tokens
    brief = engine or brief
    count_tokens('warm tokenizer')
    results = []
    with patch('grant_agent.task_memory_maintenance.schedule'):
        for index, (topic, ask) in enumerate(ASKS):
            started = time.perf_counter()
            section = brief.briefing(ask, root=root)
            cold = (time.perf_counter() - started) * 1000
            timings = []
            for _ in range(3):
                started = time.perf_counter()
                section = brief.briefing(ask, root=root)
                timings.append((time.perf_counter() - started) * 1000)
            episodes = brief.relevant_episodes(ask, root=root)
            results.append({'id': str(index), 'topic': topic, 'ask': ask, 'briefing': section,
                            'tokens': count_tokens(section), 'coldMs': cold, 'warmMs': statistics.median(timings),
                            'episodes': [{k: r[k] for k in ('id', 'source', 'title', 'summary', 'decisions', 'done_means', 'open_items', 'files')}
                                         for r in episodes[:5]]})
    return results


JUDGE_SCHEMA = object_schema({'scores': {'type': 'array', 'items': object_schema({
    'id': TEXT, 'score': {'type': 'integer', 'minimum': 1, 'maximum': 5}, 'reason': TEXT,
    'relevant': {'type': 'array', 'items': {'type': 'boolean'}}})}})


def judge(rows, directory):
    shuffled = list(rows)
    random.Random(40).shuffle(shuffled)
    scores, receipts = [], []
    for offset in range(0, len(shuffled), 5):
        batch = []
        for row in shuffled[offset:offset + 5]:
            item = {k: row[k] for k in ('id', 'ask', 'briefing')}
            item['episodes'] = [{**{k: r[k] for k in ('id', 'source', 'title')},
                                 'summary': r['summary'][:700], 'decisions': str(r['decisions'])[:400],
                                 'done_means': r['done_means'][:300], 'open_items': str(r['open_items'])[:300],
                                 'files': [{'path': f['path'], 'symbols': f['symbols'][:3]} for f in r['files'][:6]]}
                                for r in row['episodes']]
            batch.append(item)
        prompt = ('Blindly score each briefing: would an agent starting this task know what to change, '
                  'what was decided, and what done means? 1 irrelevant/empty; 2 weak generic pointers; '
                  '3 relevant pointers but decisions or acceptance missing; 4 actionable locations, decisions and acceptance; '
                  '5 precise, current, evidence-rich handoff including remaining work. Do not reward length or confident unsupported claims. '
                  'Score ONLY facts present in the rendered briefing. The separate episode records are for precision labels '
                  'and checking support; do not award briefing credit for omitted episode details. '
                  'For every returned episode in order give a relevant boolean: does it directly inform this ask, rather than incidental word overlap? '
                  'No phase labels or comparative results are available. Only use provided data.\n' + json.dumps(batch, ensure_ascii=False))
        checkpoint = directory / ('batch-' + hashlib.sha256(prompt.encode()).hexdigest() + '.json')
        if checkpoint.exists():
            cached = json.loads(checkpoint.read_text(encoding='utf-8'))
            answer, receipt = cached['answer'], cached['receipt']
        else:
            answer, receipt = json_call(prompt, JUDGE_SCHEMA, 'gpt-6.1-sol', directory)
            checkpoint.write_text(json.dumps({'answer': answer, 'receipt': receipt}), encoding='utf-8')
        expected = {r['id']: len(r['episodes']) for r in batch}
        if len(answer['scores']) != len(batch) or {s['id'] for s in answer['scores']} != set(expected):
            raise ValueError('Judge must score every case exactly once')
        for score in answer['scores']:
            if len(score['relevant']) != expected[score['id']]:
                raise ValueError('Judge must label every episode')
        scores.extend(answer['scores'])
        receipts.append(receipt)
    return scores, receipts


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--root', type=Path, default=Path.cwd())
    parser.add_argument('--phase', choices=('before', 'after'), required=True)
    parser.add_argument('--directory', type=Path, default=Path('D:/NeyviaRuns/task-briefing-eval'))
    parser.add_argument('--capture-only', action='store_true')
    parser.add_argument('--rejudge', action='store_true', help='Keep the frozen capture; archive earlier judgments and judge again')
    parser.add_argument('--baseline-store', type=Path, help='Read-only pre-change SQLite snapshot, for a reconstructed before capture')
    parser.add_argument('--baseline-ref', default='967385645530143423f41d4657d19df137e618a7')
    args = parser.parse_args()
    args.directory.mkdir(parents=True, exist_ok=True)
    path = args.directory / (args.phase + '.json')
    if path.exists():
        result = json.loads(path.read_text(encoding='utf-8'))
        if result['asksHash'] != hashlib.sha256(json.dumps(ASKS).encode()).hexdigest():
            raise ValueError('Frozen cohort differs; select a fresh --directory and preserve the old receipts')
    else:
        if args.baseline_store:
            if args.phase != 'before':
                raise ValueError('A frozen baseline store is valid only for --phase before')
            with frozen_t4(args.root.resolve(), args.baseline_store, args.baseline_ref) as engine:
                cases = capture(args.root, engine)
        else:
            cases = capture(args.root)
        result = {'phase': args.phase, 'asksHash': hashlib.sha256(json.dumps(ASKS).encode()).hexdigest(), 'cases': cases,
                  'baselineStore': str(args.baseline_store) if args.baseline_store else None,
                  'baselineRef': args.baseline_ref if args.baseline_store else None}
        path.write_text(json.dumps(result, indent=2), encoding='utf-8')
    if args.capture_only:
        print(json.dumps({'captured': len(result['cases']), 'path': str(path)}))
        return
    if args.rejudge and 'scores' in result:
        result.setdefault('judgeHistory', []).append({k: result[k] for k in ('scores', 'judgeCalls', 'metrics') if k in result})
        result.pop('scores')
    if 'scores' not in result:
        result['scores'], result['judgeCalls'] = judge(result['cases'], args.directory / 'judge')
    result['metrics'] = {
        'mean': statistics.mean(s['score'] for s in result['scores']),
        # Missing slots count as nonrelevant; returning only one hit cannot game p@5.
        'precisionAt5': sum(sum(s['relevant']) for s in result['scores']) / (5 * len(ASKS)),
        'warmMedianMs': statistics.median(r['warmMs'] for r in result['cases']),
        'warmMaxMs': max(r['warmMs'] for r in result['cases']),
        'meanTokens': statistics.mean(r['tokens'] for r in result['cases'])}
    result['passed'] = result['metrics']['mean'] >= 4 and result['metrics']['precisionAt5'] >= .6 and result['metrics']['warmMaxMs'] <= 300
    path.write_text(json.dumps(result, indent=2), encoding='utf-8')
    print(json.dumps({'phase': args.phase, **result['metrics'], 'passed': result['passed'], 'receipt': str(path)}))


if __name__ == '__main__':
    main()
