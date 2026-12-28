"""Read the existing normalized provider transcript; never accept agent-supplied evidence."""
from __future__ import annotations

import dataclasses
import hashlib
import json
import re
import time
from pathlib import Path
from urllib.parse import unquote

MAX_PAGES = 32
RECENT_STEPS = 32
MAX_TRAJECTORY_CHARS = 90_000
MAX_PERSON_CHARS = 120_000
REPO = Path(__file__).resolve().parents[3]
# A recorded action step of the shared browser or agent desktop (laya_drive rows). Tool results that report shared
# state (browser.state's tabs, cua.state's sessions) carry every chat's steps; only this chat's own count here.
DRIVE_STEP_KEYS = frozenset({'taskId', 'surface', 'decidedBy', 'dispatched'})
OMITTED_STEP = {'omitted': "a recorded action step of another chat, or one with no chat recorded; not this chat's work"}
_DRIVE_MARKER = re.compile(r'(?:(?<!\\)\\+)?"decidedBy\\*"')
_JSON = json.JSONDecoder()


def digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, ensure_ascii=False, default=str).encode()).hexdigest()


def chat_key(value):
    """The provider's own chat id: ``external:<app>:<host>:<id>`` and the bare ``<id>`` name the same chat."""
    from ..connected_sessions.registry import parse_session_id
    text = str(value or '').strip()
    parsed = parse_session_id(text)
    return parsed[2] if parsed else unquote(text)


def own_steps(value, chat):
    """(value, how many left out): recorded action steps of other chats, at any depth and inside JSON text, are left
    out. A step with no chat recorded (written before steps named their chat) is left out too, never assumed ours."""
    if isinstance(value, dict):
        if DRIVE_STEP_KEYS <= value.keys():
            return (value, 0) if chat and chat_key(value.get('chatId')) == chat else (dict(OMITTED_STEP), 1)
        scoped, count = {}, 0
        for key, item in value.items():
            scoped[key], found = own_steps(item, chat)
            count += found
        return (scoped, count) if count else (value, 0)
    if isinstance(value, list):
        scoped, count = [], 0
        for item in value:
            item, found = own_steps(item, chat)
            scoped.append(item)
            count += found
        return (scoped, count) if count else (value, 0)
    if isinstance(value, str) and 'decidedBy' in value:
        return _own_text(value, chat)
    return value, 0


def _own_text(text, chat):
    """Tool output is text: a whole JSON document, or JSON inside other words (a script's "Output:" line), possibly cut
    short. Decode the innermost complete JSON around each step and rewrite only what changes."""
    try:
        whole = json.loads(text)
    except ValueError:
        whole = None
    if isinstance(whole, (dict, list, str)):
        scoped, count = _own_text(whole, chat) if isinstance(whole, str) else own_steps(whole, chat)
        return (json.dumps(scoped, ensure_ascii=False) if count else text), count
    parts, end, count = [], 0, 0
    for match in _DRIVE_MARKER.finditer(text):
        if match.start() < end:
            continue
        position, tries = match.start(), 0
        while tries < 64:
            position = max(text.rfind('{', end, position), text.rfind('[', end, position))
            if position < 0:
                break
            tries += 1
            try:
                value, stop = _JSON.raw_decode(text, position)
            except ValueError:
                continue
            if stop <= match.start():
                continue
            scoped, found = own_steps(value, chat)
            parts += [text[end:position], json.dumps(scoped, ensure_ascii=False) if found else text[position:stop]]
            count += found
            end = stop
            break
    if not count:
        return text, 0
    parts.append(text[end:])
    return ''.join(parts), count


def _step_id(row):
    return row.get('_judgeStepId') or f"step-{row['seq']}"


def judge_observation(data):
    """Project every native/MCP wrapper onto claim metadata only, with no execution or result fields."""
    def named(value):
        canonical = '.' + re.sub(r'[^a-z0-9]+', '.', str(value or '').casefold()).strip('.') + '.'
        return next(('neyvia.judge.' + operation for operation in ('checkpoint', 'contest', 'contracts')
                     if '.judge.' + operation + '.' in canonical), None)
    operation, nodes, stack = None, [], [data]
    for _ in range(24):
        if not stack:
            break
        node = stack.pop()
        nodes.append(node)
        operation = operation or next((found for key in ('name', 'tool', 'toolId', 'tool_id', 'operation')
                                       if (found := named(node.get(key)))), None)
        lines = node.get('lines') or node.get('cl')
        match = re.search(r'\bjudge[._](checkpoint|contest|contracts)\s*\(', lines) if isinstance(lines, str) else None
        if match:
            operation = operation or 'neyvia.judge.' + match[1]
        for key in ('arguments', 'args', 'input', 'arguments_json'):
            value = node.get(key)
            if isinstance(value, str):
                try:
                    value = json.loads(value)
                except ValueError:
                    value = {'lines': value} if str(node.get('name') or '').endswith(('cl', '.cl', '_cl')) else None
            if isinstance(value, dict):
                stack.append(value)
    if not operation:
        return None
    metadata = {'operation': operation, 'judgeCallIsClaimNotEvidence': True}
    for key in ('claim', 'verdictId', 'stepIds'):
        value = next((node[key] for node in reversed(nodes) if key in node), None)
        if key == 'stepIds' and isinstance(value, list):
            metadata['citedStepIds'] = [step for step in value[:24] if isinstance(step, str)]
        elif isinstance(value, str):
            metadata[key] = value[:8000] if key == 'claim' else value[:100]
    return metadata


def is_judge_call(data):
    return judge_observation(data) is not None


def _native_recent(adapter, rows):
    """Restore full recent tool arguments/results from the adapter's already-recorded live calls or turn receipt."""
    from ..connected_sessions.neyvia_items import saved_activity, with_command
    calls_by_turn = {}
    for row in rows[-RECENT_STEPS:]:
        if row.get('kind') != 'tool' or '#tool-' not in str(row.get('id') or ''):
            continue
        turn_id, call_id = row['id'].split('#tool-', 1)
        if turn_id not in calls_by_turn:
            with adapter._lock:
                live = next((run.live for run in adapter._runs.values() if run.turn_id == turn_id), None)
                calls = {key: dict(value) for key, value in live._calls.items()} if live is not None else None
            if calls is None:
                try:
                    turn = adapter._store().get_turn(turn_id, hydrate=False)
                    if str(turn.get('conversationId') or '') != adapter._conversation_id(row['_sessionId']):
                        raise ValueError('recorded activity belongs to another chat')
                    calls = {segment['id']: with_command(segment, adapter._commands(turn))
                             for segment in saved_activity(turn) if segment.get('kind') == 'tool'}
                except KeyError:
                    calls = {}
            calls_by_turn[turn_id] = calls
        call = calls_by_turn[turn_id].get(call_id)
        if not call:
            continue
        data = row['data']
        data['args'] = call.get('input') or ''
        data['argsTruncated'] = False
        data['recordedResult'] = call.get('error') or call.get('output') or ''
        data['output'] = data['recordedResult']
        data['outputTruncated'] = False
        raw_input = call.get('input') or ''
        try:
            parsed = json.loads(raw_input)
        except (ValueError, TypeError):
            parsed = {}
        command = parsed.get('command') or parsed.get('cmd') if isinstance(parsed, dict) else ''
        if command:
            data['command'] = command
        elif data.get('category') == 'command':
            data['command'] = raw_input


def _claude_recent(adapter, session_id, rows):
    """Restore truncated arguments from the exact source offset already used as Claude's stable sequence ID."""
    from ..connected_sessions.claude_transcript import SEQ_SHIFT, read_line_at
    selected = [row for row in rows[-RECENT_STEPS:] if row.get('kind') == 'tool' and
                ((row.get('data') or {}).get('argsTruncated') or (row.get('data') or {}).get('inputTruncated'))]
    if not selected:
        return
    _, path = adapter._locate(session_id)
    records = {}
    for row in selected:
        offset = row['seq'] >> SEQ_SHIFT
        if offset not in records:
            records[offset] = json.loads(read_line_at(path, offset))
        blocks = (records[offset].get('message') or {}).get('content') or []
        raw = next((block.get('input') for block in blocks if isinstance(block, dict) and
                    block.get('type') == 'tool_use' and block.get('id') == row.get('id')), None)
        if not isinstance(raw, dict):
            continue
        data = row['data']
        data.update(args=json.dumps(raw, ensure_ascii=False), argsTruncated=False, inputTruncated=False)
        if data.get('category') == 'command':
            data['command'] = str(raw.get('command') or '')


def _summary(step):
    data = step['data']
    fields = {key: data[key] for key in ('name', 'category', 'status', 'exitCode', 'files', 'command', 'decision', 'answers',
                                       'operation', 'claim', 'verdictId', 'citedStepIds', 'judgeCallIsClaimNotEvidence') if key in data}
    # Deterministic shortening: never ask a model to reinterpret older evidence.
    return {**step, 'data': fields, 'summary': True, 'contentSha256': digest(data)}


def _manual_checks(items, project, state_root):
    """Only manuals whose actions occur in this trajectory, plus project standing lines."""
    from .. import learned_rules
    from ..neyvia_manuals import REPO as manual_repo, records
    names = set()
    for item in items:
        data = item.get('data') or {}
        if item.get('kind') == 'tool':
            names.add(str(data.get('name') or ''))
            args = data.get('args') or data.get('input')
            if isinstance(args, str):
                try:
                    args = json.loads(args)
                except ValueError:
                    args = {}
            if isinstance(args, dict):
                names.add(str(args.get('tool') or args.get('name') or args.get('toolId') or args.get('tool_id') or ''))
    checks = []
    for record in records():
        source = manual_repo / record.get('clSource', '')
        if not source.is_file():
            continue
        text = source.read_text(encoding='utf-8-sig')
        actions = [line.split('(', 1)[0].split()[1] for line in text.splitlines() if line.startswith('A ') and len(line.split()) > 1]
        relevant = any(name in text or name.removeprefix('neyvia.') in actions for name in names if name)
        if relevant:
            lines = [line for line in text.splitlines() if line.startswith(('C ', 'X '))]
            if lines:
                checks.append({'manual': record['id'], 'lines': lines[:40]})
        if sum(len(json.dumps(row)) for row in checks) > 14_000:
            break
    standing = [{'id': row['id'], 'line': learned_rules.wording(row), 'check': row.get('check')}
                for row in learned_rules.active(state_root, scope=project) if str(row.get('cl') or '').startswith(('C ', 'X '))]
    return {'manuals': checks, 'standingLines': standing[:40]}


def build(broker, record, deadline):
    from ..connected_sessions.authors import decorate
    from ..connected_sessions.registry import jsonable, parse_session_id
    session_id = record.get('sessionId')
    parsed = parse_session_id(session_id or '')
    chat = chat_key(session_id)
    if not parsed:
        raise ValueError('the host has no recorded chat binding yet')
    adapter = broker._adapter(parsed[0])
    items, before, exhausted = {}, None, False
    for _ in range(MAX_PAGES):
        if time.monotonic() >= deadline:
            raise TimeoutError('reading the recorded trajectory timed out')
        page = adapter.read(session_id, cursor=None, before_seq=before, limit=200)
        data = jsonable(dataclasses.asdict(page) if dataclasses.is_dataclass(page) else page)
        rows = data.get('items') or []
        for row in rows:
            if isinstance(row.get('seq'), int):
                items[row['seq']] = row
        seqs = [row['seq'] for row in rows if isinstance(row.get('seq'), int)]
        if not seqs or not data.get('has_earlier'):
            exhausted = True
            break
        next_before = min(seqs)
        if before is not None and next_before >= before:
            break
        before = next_before
    if not exhausted:
        raise ValueError('chat exceeds the bounded transcript read; complete person-message coverage unavailable')
    rows = sorted(items.values(), key=lambda row: row['seq'])
    # Native already records activity beyond its visible turn slots. Read that same overflow on demand, rather
    # than judge the display's abbreviated rows or create a second recorder.
    expanded = []
    seen = {row.get('id') for row in rows}
    for row in rows:
        expanded.append(row)
        more = (row.get('data') or {}).get('more')
        hook = getattr(adapter, 'turn_activity', None)
        if not isinstance(more, dict) or not callable(hook) or not more.get('turnId'):
            continue
        if time.monotonic() >= deadline:
            raise TimeoutError('reading folded trajectory activity timed out')
        hidden = hook(session_id, more['turnId'], more.get('from', 0))
        if len(hidden) > 6400:
            raise ValueError('folded turn exceeds bounded trajectory metadata')
        for item in hidden:
            item = jsonable(dataclasses.asdict(item) if dataclasses.is_dataclass(item) else item)
            if item.get('id') in seen:
                continue
            seen.add(item.get('id'))
            item['_judgeStepId'] = 'step-' + digest(item.get('id'))[:16]
            item['_judgeAnchor'] = {'turnId': more['turnId'], 'from': more.get('from', 0)}
            expanded.append(item)
    rows = decorate(broker.root, session_id, expanded)
    if parsed[0] == 'neyvia':
        for row in rows[-RECENT_STEPS:]:
            row['_sessionId'] = session_id
        _native_recent(adapter, rows)
    elif parsed[0] == 'claude-code':
        _claude_recent(adapter, session_id, rows)
    output_reader = getattr(adapter, 'tool_output', None)
    if parsed[0] != 'neyvia' and callable(output_reader):
        for row in rows[-RECENT_STEPS:]:
            data = row.get('data') or {}
            if row.get('kind') == 'tool' and data.get('outputTruncated'):
                if time.monotonic() >= deadline:
                    raise TimeoutError('reading complete recent tool results timed out')
                full = output_reader(session_id, row['id'])
                if isinstance(full, str):
                    data.update(output=full, outputTruncated=False)
    # The provider may receive host context prepended to the person's words. Reuse the admitted
    # run tasks to recover exact authored text; those packets remain trajectory data, never person messages.
    admitted = broker.store.session_runs(session_id)
    if len(admitted) > 6400:
        raise ValueError('admitted chat history exceeds bounded person-message recovery')
    tasks = {str(run.get('taskText')) for run in admitted
             if run.get('taskAuthor') == 'person' and run.get('taskText')}
    people = []
    steps = []
    for row in rows:
        data = row.get('data') or {}
        # The author's receipt overrides provider user-role (judge/coach steers are not the person).
        if row.get('kind') == 'user' and data.get('author', 'person') == 'person' and not data.get('capacityContinue'):
            text = str(data.get('text') or '')
            candidates = [task for task in tasks if text == task or text.endswith('\n' + task)]
            # Prefer the longest admitted suffix: a later short request can itself be a suffix of an older one.
            authored = max(candidates, key=len) if candidates else text
            people.append({'stepId': _step_id(row), 'text': authored})
        if row.get('kind') not in {'user', 'assistant', 'tool', 'approval', 'question', 'diff', 'goal', 'notice', 'compaction'}:
            continue
        clean = {key: value for key, value in data.items() if key not in {'base64', 'image', 'images'}}
        if row.get('kind') != 'user':
            # The person's words stay exact; tool results keep only this chat's recorded action steps.
            clean, omitted = own_steps(clean, chat)
            if omitted:
                clean = {**clean, 'otherChatStepsOmitted': omitted}
        observation = judge_observation(clean) if row.get('kind') == 'tool' else None
        if observation is not None:
            # A previous verdict and its model text never become evidence for the next verdict.
            clean = observation
        steps.append({'id': _step_id(row), 'itemId': row.get('id'), 'seq': row['seq'] if not row.get('_judgeAnchor') else None,
                      'kind': 'judge_observation' if observation is not None else row.get('kind'), 'at': row.get('at'), 'data': clean})
    if sum(len(row['text']) for row in people) > MAX_PERSON_CHARS:
        raise ValueError('person messages exceed the bounded context; refusing to truncate their words')
    # The run store contains the admitted task even before a provider first flushes its transcript.
    task = str(record.get('taskText') or '')
    if task and record.get('taskAuthor') == 'person' and not any(row['text'] == task for row in people):
        people.append({'stepId': 'run-task', 'text': task})
        steps.append({'id': 'run-task', 'kind': 'user', 'data': {'text': task, 'author': 'person', 'source': 'admitted run task'}})
    if sum(len(row['text']) for row in people) > MAX_PERSON_CHARS:
        raise ValueError('person messages exceed the bounded context; refusing to truncate their words')
    steps.append({'id': 'run-state', 'kind': 'host_run', 'data': {
        'state': record.get('state'), 'recordedToolSteps': sum(row['kind'] == 'tool' for row in steps),
        'workspaceRoot': record.get('workspaceRoot'), 'outputs': record.get('outputs'),
        'outputSnapshots': record.get('outputSnapshots'), 'evidenceWarnings': record.get('evidenceWarnings')}})
    last = next((row for row in reversed(steps) if row.get('itemId')), {})
    index = {row['id']: {'itemId': row.get('itemId') or last.get('itemId'), 'seq': row.get('seq') or last.get('seq')} for row in steps}
    for row in rows:
        if row.get('_judgeAnchor'):
            index[_step_id(row)] = {'itemId': row.get('id'), 'seq': None, **row['_judgeAnchor']}
    checks = _manual_checks(rows, record.get('workspaceRoot'), broker.root)
    return {'personMessages': people, 'steps': steps, 'stepIndex': index, 'checks': checks,
            'fingerprints': {row['id']: digest(row) for row in steps}}


def bounded_steps(steps):
    """Recent records in full within the hard context bound; older records retain deterministic facts and hashes."""
    recent = min(RECENT_STEPS, len(steps))
    rows = [_summary(step) for step in steps[:-recent]] + steps[-recent:] if recent else []
    while len(json.dumps(rows, ensure_ascii=False)) > MAX_TRAJECTORY_CHARS and recent > 0:
        recent -= 1
        rows = [_summary(step) for step in steps[:-recent]] + steps[-recent:] if recent else [_summary(step) for step in steps]
    if len(json.dumps(rows, ensure_ascii=False)) > MAX_TRAJECTORY_CHARS:
        # Long command arguments in old steps are represented by size/hash rather than truncated into false commands.
        rows = [{**step, 'data': {'category': step['data'].get('category'), 'name': step['data'].get('name'),
                                'status': step['data'].get('status'), 'exitCode': step['data'].get('exitCode')},
                 'summary': True, 'contentSha256': digest(step['data'])} for step in steps]
    if len(json.dumps(rows, ensure_ascii=False)) > MAX_TRAJECTORY_CHARS:
        raise ValueError('trajectory metadata exceeds context bound')
    return rows
