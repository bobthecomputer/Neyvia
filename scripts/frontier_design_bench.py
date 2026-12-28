"""Run one inexpensive, resumable blind design round through the linked Neyvia pack.

python scripts/frontier_design_bench.py proof/design48/round4 --data config/design_bench/round4 --build --workers 3
python scripts/frontier_design_bench.py proof/design48/round4 --data config/design_bench/round4
Each run folder freezes its inputs, helper requests, rendered pages and ballots. --build builds every missing
(brief, arm) site with at most --workers builders at a time; the plain run stages ballots, asks the Codex judge through
a Neyvia helper and reads the Opus judge's reply from receipts/claude-code/<batch>-reply.txt once it is written.
Requires Neyvia running on this PC: builders and the Codex judge start as Codex chats through its chat API.
"""
from __future__ import annotations

import argparse
import hashlib
import itertools
import json
import math
import os
from pathlib import Path
import random
import secrets
import shutil
import subprocess
import sys
import time
from urllib.parse import quote, urljoin

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / 'src'))
from grant_agent import neyvia_design_taste as design
from grant_agent import design_journey
from grant_agent.design_references import similarity
from grant_agent.resource_admission import host_lock
from human_journey import check_steps, run as drive

DATA = REPO / 'config/design_bench'
ASTRA = 'gpt-6.2-astra'
# Who builds: Codex chats on Astra through Neyvia's chat API, or Claude Opus sub-agents of the chat running the round
# (same model and effort on both arms either way). Set with --builder; frozen in inputs.json.
BUILDER = 'codex'
SUBAGENT = 'claude-opus-5-5'
JUDGES = [('claude-code', 'claude-opus-5-5'), ('codex', ASTRA)]
LOOK = (REPO / 'scripts/design_look.py').as_posix()


def read(path):
    return json.loads(path.read_text(encoding='utf-8'))


def save(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_suffix('.tmp')
    temp.write_text(json.dumps(value, ensure_ascii=False, indent=2), encoding='utf-8')
    temp.replace(path)


class Host:
    """Neyvia's chat API on this PC: starts Codex chats the owner sees in the sidebar and reads their replies.

    neyvia.helper.start refuses outside sessions, so the round starts its builders and its Codex judge here.
    """
    API = 'http://127.0.0.1:47881'

    def __init__(self):
        import http.cookiejar
        import urllib.request
        self.opener = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(http.cookiejar.CookieJar()))
        self.post('/api/auth/local-session', {})

    def post(self, path, body, timeout=180):
        import urllib.request
        request = urllib.request.Request(self.API + path, data=json.dumps(body).encode(), headers={'Content-Type': 'application/json'})
        for attempt in range(4):
            try:
                with self.opener.open(request, timeout=timeout) as reply:
                    return json.loads(reply.read().decode('utf-8'))
            except OSError:
                if attempt == 3:
                    raise
                time.sleep(15)

    def command(self, name, payload):
        reply = self.post('/api/backend', {'command': name, 'payload': payload})
        if not reply.get('ok'):
            raise RuntimeError(f'{name}: {str(reply)[:400]}')
        return reply.get('data') or {}


_HOST = None


def host():
    global _HOST
    if _HOST is None:
        _HOST = Host()
    return _HOST


TERMINAL = {'completed', 'failed', 'interrupted', 'cancelled', 'waiting_input', 'waiting_approval'}


def helper(folder, path, agent, model, prompt, *, read_only=False, wait=900):
    request = dict(folder=str(folder), agent=agent, model=model, brief=prompt, effort='medium',
                   permissionMode='read-only' if read_only else 'full')
    if path.exists():
        record = read(path)
        if record['request'] != request:
            raise ValueError(f'Input changed for {path}. Start a fresh round.')
    else:
        record = dict(request=request, requestId='design48-' + secrets.token_hex(10))
        save(path, record)
    if not record.get('sessionId'):
        started = host().command('connected_session_new_command', dict(
            app=agent, cwd=Path(folder).as_posix(), message=prompt, requestId=record['requestId'],
            options=dict(model=model, effort='medium', permissionMode=request['permissionMode'])))
        record.update(runId=started['runId'], sessionId=started['sessionId'], reply=dict(status=started.get('state')))
        save(path, record)
    deadline = time.monotonic() + wait
    while True:
        page = host().command('connected_session_read_command', dict(id=record['sessionId'], limit=40))
        run = page.get('run') or {}
        state = run.get('state')
        text = next((str((item.get('data') or {}).get('text') or '') for item in reversed(page.get('items') or [])
                     if item.get('kind') == 'assistant'), '')
        record['reply'] = dict(status=state, model=run.get('model'), effort=run.get('effort'),
                               permissionMode=run.get('permissionMode'), error=run.get('error'),
                               waiting=run.get('waiting'), result=text)
        save(path, record)
        if state in TERMINAL:
            break
        if time.monotonic() > deadline:
            raise TimeoutError(f"{record['sessionId']} remains {state}. Resume this round to poll the same chat.")
        time.sleep(20)
    reply = record['reply']
    if reply.get('status') != 'completed' or reply.get('model') != model:
        raise RuntimeError(str(reply.get('error') or reply['status']))
    return reply


def prepare(root, data, brief, arm):
    key = brief['id']
    folder = root / arm / key
    folder.mkdir(parents=True, exist_ok=True)
    receipt = root / 'receipts' / arm / (key + '.json')
    prompt = brief['brief'] + (' Use the supplied files in brand/.' if brief.get('brand') else '')
    prompt += (' Deliver index.html and local assets. Use separate HTML pages for requested destinations. '
               'Exercise the required user journey in a headless browser, including persistence when requested. '
               'Supply journey.json as an array of at most 18 real steps through the primary flow, starting on index.html. '
               'Steps: ' + design_journey.SCHEMA + '. End with a wait for the user-visible result. '
               'Report exact actions, outcomes and failures. Work only in your assigned folder. No installs, '
               'visible windows or additional agents. All interactions must work offline.')
    if brief.get('brand') and not (folder / 'brand').exists():
        shutil.copytree(data / 'brands' / brief['brand'], folder / 'brand', dirs_exist_ok=True)
    if arm == 'plain':
        prompt += (' Use plain Astra with native file tools. Omit design tools and skills.' if BUILDER == 'codex' else
                   ' Use only your native file and shell tools. Omit design tools, Neyvia tools and skills.')
    else:
        sheet = folder / 'design-directions.json'
        if not sheet.exists():
            args = dict(brief=brief['brief'], sector=brief['sector'], seed=int.from_bytes(key.encode()[:3], 'big'))
            if brief.get('brand'):
                supplied = read(folder / 'brand/brand.json')
                args['brand'] = dict(ink=supplied['ink'], paper=supplied['paper'], logo='brand/' + supplied['asset'],
                                     name=supplied['name'])
            deal = design.directions(root, args)
            save(sheet, deal['options'])
        prompt += (' Read design-directions.json. Choose one direction (the bold one stays a real option) around '
                   'something only this brief has, and follow its job block: the first screen at both widths, the '
                   "client's exact name, every named screen and the mustShow facts. Use the credited reference "
                   'principles and client assets. Then run: python ' + LOOK + ' . It replays journey.json exactly '
                   'as the reviewer will, renders every page at 390 and 1440 px and writes .look/LOOK.md. Open and '
                   'look at .look/contact-390.png, .look/contact-1440.png and .look/journey.png. Fix every Fail and '
                   'the most consequential design problem you see in the pictures, then run it again until it '
                   'reports no Fails.')
    # Identical neutral launch text prevents public-page keywords in the client
    # brief from triggering the host's automatic art-direction hint on the control.
    work_order = folder / 'BUILD.md'
    if work_order.exists() and work_order.read_text(encoding='utf-8') != prompt:
        raise ValueError(f'Builder input changed for {folder}. Use a fresh round.')
    work_order.write_text(prompt, encoding='utf-8')
    return folder, receipt


def site_digest(folder):
    digest = hashlib.sha256()
    for path in sorted(folder.rglob('*')):
        relative = path.relative_to(folder)
        if any(part.startswith('.') for part in relative.parts) or not path.is_file():
            continue
        if not path.resolve().is_relative_to(folder):
            raise ValueError(f'Asset outside the output directory: {relative}')
        digest.update(relative.as_posix().encode() + b'\0')
        with path.open('rb') as stream:
            digest.update(hashlib.file_digest(stream, 'sha256').digest())
    return digest.hexdigest()


def journey_steps(folder):
    steps = read(folder / 'journey.json')
    if not isinstance(steps, list) or not 2 <= len(steps) <= 18 or not all(isinstance(s, dict) for s in steps):
        raise ValueError('Expected a bounded user journey')
    if steps[-1].get('action') != 'wait' or not steps[-1].get('text') or not any(
        step.get('action') in ('type', 'click', 'press') for step in steps
    ):
        raise ValueError('Expected a real interaction and an observable result')
    allowed = {'action', 'role', 'name', 'text', 'label', 'value', 'key'}
    if any(set(step) - allowed or step['action'] not in {'click','type','press','open','wait'} for step in steps):
        raise ValueError('Unsupported journey step')
    check_steps(steps)
    return steps


def build(root, brief, arm):
    key = brief['id']
    folder, receipt = prepare(root, data, brief, arm)
    if BUILDER == 'codex':
        helper(folder, receipt, 'codex', ASTRA, 'Complete BUILD.md in the current folder using its specified resources.',
               wait=3600)
    elif not receipt.is_file() or (read(receipt).get('reply') or {}).get('status') != 'completed':
        # The chat running the round starts the sub-agent and records its final reply here first.
        raise RuntimeError(f'Build {arm}/{key} with a {SUBAGENT} sub-agent and record its reply in {receipt}')
    if not (folder / 'index.html').is_file():
        raise ValueError(f'Builder completed without {folder / "index.html"}')
    source = site_digest(folder)
    url, server = design._target(str(folder / 'index.html'))
    try:
        flow = design_journey.replay(folder, url, root / 'journeys' / arm / key)
        flow.pop('steps')
        pages = sorted(folder.rglob('*.html'))
        pages = [p for p in pages if not any(part.startswith('.') for part in p.relative_to(folder).parts)]
        if len(pages) > 24:
            raise ValueError(f'Unexpected page count in {folder}')
        reports = []
        for page in pages:
            relative = page.relative_to(folder).as_posix()
            page_url = urljoin(url, quote(relative))
            report = design.check(root, dict(url=page_url, widths=[1440, 390]))
            if report['errors'] or set(report['screenshots']) != {'1440', '390'}:
                raise ValueError(f'Incomplete render for {page}')
            reports.append(dict(page=relative, source=source, **report))
            if relative == 'index.html':
                reports[-1]['flow'] = flow
    finally:
        server.shutdown()
        server.server_close()
    if site_digest(folder) != source:
        raise ValueError('Builder output changed during review. Repeat the capture.')
    save(root / 'readings' / arm / (key + '.json'), reports)
    return reports


def stage_ballot(root, brief, reports, agent, batch):
    key = brief['id']
    packet = root / 'ballots' / agent / batch / key
    mapping = root / 'keys' / agent / (key + '.json')
    if not mapping.exists():
        order = ['plain', 'neyvia']
        random.SystemRandom().shuffle(order)
        save(mapping, dict(zip('AB', order)))
    sides = read(mapping)
    hashes = {}
    copies = []
    flow_files = {}
    for side, arm in sides.items():
        dest = packet / side
        for i, report in enumerate(reports[arm]):
            groups = dict(report['screenshots'])
            if 'flow' in report:
                flow = report['flow']
                groups['journey'] = flow['shots']
                flow_path = dest / 'flow.json'
                flow_files[flow_path] = dict(actions=flow['actions'], expected=flow['expected'],
                                             reached=flow['reached'], pageErrors=len(flow['errors']),
                                             journeyFileError=flow.get('journeyError'))
                hashes[f'{side}/flow.json'] = hashlib.sha256(json.dumps(flow_files[flow_path],
                    ensure_ascii=False, sort_keys=True).encode()).hexdigest()
            for width, shots in groups.items():
                for j, shot in enumerate(shots):
                    name = f'{i+1:02}-{width}-{j+1:02}.png'
                    target = dest / name
                    copies.append((shot, target))
                    hashes[f'{side}/{name}'] = hashlib.sha256(Path(shot).read_bytes()).hexdigest()
    receipt = root / 'receipts' / agent / (key + '-vote.json')
    manifest = receipt.with_suffix('.images.json')
    if manifest.exists() and hashes != read(manifest):
        raise ValueError('Ballot renders changed. Use a fresh round before judging.')
    for shot, target in copies:
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(shot, target)
    for path, value in flow_files.items():
        save(path, value)
    save(manifest, hashes)
    save(packet / 'brief.json', dict(brief=brief['brief']))
    return sides


def ballot_prompt(sides):
    return ('For each listed folder, read its brief.json, inspect A and B at both widths and their journey '
            'screenshots and flow.json. Use only these folders. Which design better serves each client? '
            'Consider typography, layout, colour, legibility, usability and adherence. '
            'Use a tie when evidence is insufficient. Return one JSON object keyed by folder, each value '
            'with pick (A, B, or tie) and a reason naming visible evidence. Folders: ' + ', '.join(sides))


def vote(root, briefs, reports, agent, model):
    batch = 'all' if len(briefs) != 1 else briefs[0]['id']
    sides = {b['id']: stage_ballot(root, b, reports[b['id']], agent, batch) for b in briefs}
    packet = root / 'ballots' / agent / batch
    prompt = ballot_prompt(sides)
    if agent == 'claude-code':
        # The Opus judge is a sub-agent of the chat running the round: it reads only the packet and returns JSON.
        ask, answer = root / 'receipts' / agent / (batch + '-request.json'), root / 'receipts' / agent / (batch + '-reply.txt')
        save(ask, dict(folder=str(packet), model=model, prompt=prompt))
        if not answer.is_file():
            return None
        text = answer.read_text(encoding='utf-8')
    else:
        receipt = root / 'receipts' / agent / (batch + '-decisions.json')
        text = helper(packet, receipt, agent, model, prompt, read_only=True, wait=3600)['result']
    body = text.strip()
    body = body[body.index('{'):body.rindex('}') + 1]
    ballots = json.loads(body)
    if not isinstance(ballots, dict) or ballots.keys() != sides.keys():
        raise ValueError('Missing or unexpected brief in the blind verdict')
    results = {}
    for key, ballot in ballots.items():
        pick = ballot.get('pick')
        reason = ballot.get('reason')
        if pick not in ('A', 'B', 'tie') or not isinstance(reason, str) or not reason.strip():
            raise ValueError(f'Missing blind preference or reason for {key}')
        results[key] = dict(model=model, winner=sides[key].get(pick, 'tie'), pick=pick, reason=reason)
    return results


def freeze(root, data):
    files = sorted(p for p in data.rglob('*') if p.is_file())
    inputs = {str(p.relative_to(data)): hashlib.sha256(p.read_bytes()).hexdigest() for p in files}
    for path in (Path(__file__), design.RULES, Path(design.__file__), design.VENDORED / 'scripts/draw.mjs',
                 Path(design_journey.__file__), REPO / 'scripts/design_look.py', REPO / 'scripts/human_journey.py'):
        inputs[str(path.relative_to(REPO))] = hashlib.sha256(path.read_bytes()).hexdigest()
    inputs['builder'] = BUILDER
    frozen = root / 'inputs.json'
    if frozen.exists() and read(frozen) != inputs:
        raise ValueError('The briefs, assets or design path changed. Use a fresh round.')
    save(frozen, inputs)
    os.environ['NEYVIA_UI_STATE_ROOT'] = str(root)
    from grant_agent.ui_command_bus import state_root
    if state_root(root) != root:
        raise ValueError('Benchmark state root was redirected')


def build_all(root, data, briefs, workers):
    """Every missing (brief, arm) site, at most `workers` builders at a time, each in its own process."""
    jobs = [(b['id'], arm) for b in briefs for arm in random.SystemRandom().sample(['plain', 'neyvia'], 2)
            if not (root / 'readings' / arm / (b['id'] + '.json')).exists()]
    running, failed = {}, []
    while jobs or running:
        while jobs and len(running) < workers:
            key, arm = jobs.pop(0)
            log = root / 'logs' / f'{arm}-{key}.log'
            log.parent.mkdir(parents=True, exist_ok=True)
            stream = log.open('a', encoding='utf-8')
            command = [sys.executable, __file__, str(root), '--data', str(data), '--brief', key, '--arm', arm]
            running[(key, arm)] = (subprocess.Popen(command, stdout=stream, stderr=subprocess.STDOUT), stream)
            print(f'started {arm}/{key} pid={running[(key, arm)][0].pid}', flush=True)
        time.sleep(10)
        for job, (process, stream) in list(running.items()):
            if process.poll() is not None:
                stream.close()
                running.pop(job)
                print(f'finished {job[1]}/{job[0]} exit={process.returncode}', flush=True)
                if process.returncode:
                    failed.append(job)
    return failed


def run(root, data, selected, arm=None, prepare_only=False, build_only=False, workers=3):
    briefs = read(data / 'briefs.json')
    expected = [b['id'] for b in briefs]
    if selected:
        briefs = [b for b in briefs if b['id'] == selected]
        if not briefs:
            raise ValueError('Unknown brief')
    # Local renders and deals write only to this run.
    if not root.is_relative_to(REPO) or root == REPO:
        raise ValueError('Choose a dedicated output folder inside the worktree')
    root.mkdir(exist_ok=True, parents=True)
    freeze(root, data)
    if prepare_only:
        for b in briefs:
            for side in ('plain', 'neyvia'):
                prepare(root, data, b, side)
        print(f'Prepared {len(briefs)} paired briefs in {root}')
        return
    if arm:
        with host_lock(root / 'locks' / f'{arm}-{selected}.lock', timeout=1):
            build(root, data, briefs[0], arm)
        return
    if build_only:
        failed = build_all(root, data, briefs, workers)
        print('Build failures: ' + (', '.join(f'{a}/{k}' for k, a in failed) if failed else 'none'))
        return
    reports_by_brief = {}
    for b in briefs:
        reports = {}
        for side in ['plain', 'neyvia']:
            path = root / 'readings' / side / (b['id'] + '.json')
            reports[side] = read(path) if path.exists() else build(root, data, b, side)
            if reports[side][0]['source'] != site_digest(root / side / b['id']):
                raise ValueError('Saved renders belong to an earlier build. Start a new round.')
        reports_by_brief[b['id']] = reports
    verdicts = [vote(root, briefs, reports_by_brief, *judge) for judge in JUDGES]
    if any(v is None for v in verdicts):
        print('Ballots staged. Run the Opus judge on ballots/claude-code and save its JSON reply as '
              'receipts/claude-code/<batch>-reply.txt, then run this round again.')
        return
    for b in briefs:
        save(root / 'verdicts' / (b['id'] + '.json'), [judge[b['id']] for judge in verdicts])
    # Pair only entry pages from different briefs, at equal widths within the same arm.
    summary = {}
    for side in ['plain', 'neyvia']:
        entries = {}
        for path in (root / 'readings' / side).glob('*.json'):
            entries[path.stem] = next(p for p in read(path) if p['page'] == 'index.html')
        summary[side] = [{'briefs': [a, b], 'foldSimilarity': {
            w: similarity(Path(entries[a]['screenshots'][w][0]), Path(entries[b]['screenshots'][w][0]))
            for w in ('390', '1440')}} for a, b in itertools.combinations(sorted(entries), 2)]
    save(root / 'sameness.json', summary)
    # Count briefs once. Disagreement and double abstention are inconclusive.
    # Require both judges to agree and a one-sided paired sign test below .05.
    counts = dict(plain=0, neyvia=0, inconclusive=0)
    for key in expected:
        path = root / 'verdicts' / (key + '.json')
        if path.exists():
            votes = read(path)
            a, b = [v['winner'] for v in votes]
            counts[a if a == b and a in ('plain', 'neyvia') else 'inconclusive'] += 1
    decisive = counts['plain'] + counts['neyvia']
    tail = sum(math.comb(decisive, n) for n in range(counts['neyvia'], decisive + 1)) / 2**decisive
    complete = sum(counts.values()) == len(expected)
    unfinished_flows = []
    for path in (root / 'readings/neyvia').glob('*.json'):
        page = next(p for p in read(path) if p['page'] == 'index.html')
        if not page['flow']['reached'] or page['flow']['errors'] or page['flow'].get('journeyError'):
            unfinished_flows.append(path.stem)
    save(root / 'summary.json', dict(counts=counts, complete=complete, oneSidedSignP=tail,
                                     unfinishedFlows=unfinished_flows, clearNeyviaWin=complete and not unfinished_flows
                                     and counts['neyvia'] > len(expected) // 2 and tail < .05))


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('folder', type=Path)
    parser.add_argument('--data', type=Path, default=DATA, help='Folder holding briefs.json and brands/')
    parser.add_argument('--brief')
    parser.add_argument('--arm', choices=['plain', 'neyvia'], help='Build one side of --brief (used by --build)')
    parser.add_argument('--build', action='store_true', help='Build every missing site, then stop before judging')
    parser.add_argument('--workers', type=int, default=3)
    parser.add_argument('--builder', choices=['codex', 'subagent'], default='codex')
    parser.add_argument('--prepare', action='store_true', help='Deal sheets and stage client assets without model calls')
    args = parser.parse_args()
    BUILDER = args.builder
    folder = args.folder.resolve()
    if folder == REPO or not folder.is_relative_to(REPO):
        parser.error('Use a dedicated round directory inside the worktree')
    if args.arm and not args.brief:
        parser.error('--arm builds one side of one --brief')
    folder.mkdir(parents=True, exist_ok=True)
    if args.arm:
        run(folder, args.data.resolve(), args.brief, arm=args.arm)
    else:
        with host_lock(folder / 'round.lock', timeout=1):
            run(folder, args.data.resolve(), args.brief, prepare_only=args.prepare, build_only=args.build,
                workers=max(1, min(3, args.workers)))