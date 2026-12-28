"""Deterministic, measured context for a CL proposal loop.

The prefix and task never change. Old messages are durable, integrity-checked
records available through context.read rather than silently discarded data.
Host snapshots retain current state/project handles and every actionable ref.
"""
from __future__ import annotations

from collections import deque
from copy import deepcopy
import hashlib
import json
from pathlib import Path
import re
import threading

from ..durability import atomic_write_json
from .model_view import model_view
from .tokens import count_tokens, exact


class ContextBudgetError(ValueError):
    """The immutable task or current live bindings cannot fit the chosen budget."""


def _encoded(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(',', ':'), allow_nan=False)


def _saved(path):
    """What this file of the archive holds, None when there is none or it is damaged. Each message is kept in a file of
    its own that proves itself, so a damaged list or note beside them loses nothing."""
    try:
        value = json.loads(path.read_text(encoding='utf-8'))
    except (FileNotFoundError, ValueError):
        return None
    return value if isinstance(value, dict) else None


class TurnContext:
    """Bound a real host/model loop without a summarizing model or truncation.

    Example::

        context = TurnContext(task, prefix, archive_dir=run / 'history')
        prompt = context.prompt(host=host, guidance=host.help('notes'))
        proposal = model.propose(prompt)
        host.acknowledge_observations()
        context.append('proposal', proposal)
        outcome = host.execute(proposal)
        context.append('result', outcome['text'], metadata={'ok': outcome['ok']})

    The runner exposes read(handle,start,count) as context.read(...) and records
    its response like any other result. Provider usage remains authoritative;
    metrics count exact o200k text, excluding provider envelopes/hidden context.
    """

    def __init__(self, task, prefix, *, token_budget=8000, archive_dir,
                 recent_results=3, max_prefix_tokens=800):
        if not isinstance(task, str) or not task.strip(): raise ValueError('Task must be nonempty text')
        if not isinstance(prefix, str): raise ValueError('Prefix must be text')
        if type(token_budget) is not int or token_budget < 1: raise ValueError('Positive token_budget required')
        if type(recent_results) is not int or recent_results < 1: raise ValueError('Positive recent_results required')
        if count_tokens(prefix) > max_prefix_tokens: raise ContextBudgetError('Stable prefix exceeds short-prefix limit')
        self._task, self._prefix = task, prefix
        self.token_budget, self.recent_results = token_budget, recent_results
        self.archive_dir = Path(archive_dir).resolve()
        self.lock = threading.RLock()
        self.records = []
        self._completed = deque(maxlen=8)
        # Reuse our own immutable records for prompt composition. Archive
        # reads and reopening a context always verify the durable files.
        self._recent_records = {}
        self._last_index = set()
        self.last_error = None
        self.acknowledgeable_state_refs = []
        self.metrics = {'turns': 0, 'compactions': 0, 'lastTokens': 0, 'maxTokens': 0,
                        'totalTokens': 0, 'archivedRecords': 0, 'tokenizer': 'o200k_base' if exact() else 'estimate',
                        'scope': 'exact prompt text; excludes provider envelopes and hidden context'}
        if count_tokens(self._render({}, [], '')) > token_budget:
            raise ContextBudgetError('Immutable task and short prefix exceed per-turn context budget; task was not truncated')
        self.archive_dir.mkdir(parents=True, exist_ok=True)
        task_path = self.archive_dir / 'task.json'
        identity = {'task': task, 'prefix': prefix}
        known = _saved(task_path)
        if known not in (None, identity):
            raise ValueError('Archive belongs to another immutable task or prefix')
        if known is None: atomic_write_json(task_path, identity)
        listed = (_saved(self.archive_dir / 'index.json') or {}).get('records')
        whole = isinstance(listed, list) and all(isinstance(row, dict) and row.get('handle') for row in listed)
        for handle in [row['handle'] for row in listed] if whole else self._kept():
            try:
                record = self._load(handle)
            except (FileNotFoundError, ValueError, KeyError, TypeError):
                continue  # this one message is lost; the others stay, and so does its file. A file that is held raises
            self.records.append(self._row(handle, record))
            self._index(self.records[-1], record)
        self.metrics['archivedRecords'] = len(self.records)

    def _kept(self):
        """The handles of every message file, oldest first: the list can be made again from them."""
        found = [path.stem for path in self.archive_dir.glob('t*-*.json') if re.fullmatch(r't[1-9][0-9]*-[a-f0-9]{16}', path.stem)]
        return sorted(found, key=lambda handle: (int(handle[1:].split('-')[0]), handle))

    @staticmethod
    def _row(handle, record):
        role = record['role']
        return {'handle': handle, 'role': role, 'error': (record.get('metadata') or {}).get('ok') is False or role == 'error'}

    def _index(self, row, record):
        if row.get('error'):
            self.last_error = row['handle']
        if row['role'] == 'result':
            self._completed.extend(record['metadata'].get('verifiedProcedures', []))

    @property
    def task(self): return self._task

    @property
    def prefix(self): return self._prefix

    def append(self, role, content, metadata=None):
        """Write the full message before returning its immutable history handle."""
        if not isinstance(role, str) or not role: raise ValueError('History role required')
        text = content if isinstance(content, str) else _encoded(content)
        with self.lock:
            last = int(self.records[-1]['handle'][1:].split('-')[0]) if self.records else 0
            record = {'sequence': last + 1, 'role': role, 'content': text,
                      'metadata': deepcopy(metadata or {})}
            if role == 'result':
                record['metadata']['verifiedProcedures'] = re.findall(r'^R ([\w.-]+) ok \+G$', text, re.M)
            digest = hashlib.sha256(_encoded(record).encode('utf-8')).hexdigest()
            handle = 't' + str(record['sequence']) + '-' + digest[:16]
            atomic_write_json(self.archive_dir / (handle + '.json'), {'sha256': digest, 'record': record})
            self.records.append(self._row(handle, record))
            atomic_write_json(self.archive_dir / 'index.json', {'records': self.records})
            self._remember(handle, record)
            self._index(self.records[-1], record)
            self.metrics['archivedRecords'] = len(self.records)
            return handle

    def _remember(self, handle, record):
        self._recent_records[handle] = record
        if len(self._recent_records) > 2 * self.recent_results + 2:
            del self._recent_records[next(iter(self._recent_records))]

    def _load(self, handle, *, verify=False):
        if not isinstance(handle, str) or not re.fullmatch(r't[1-9][0-9]*-[a-f0-9]{16}', handle):
            raise ValueError('Invalid history handle')
        record = None if verify else self._recent_records.get(handle)
        if record is None:
            row = json.loads((self.archive_dir / (handle + '.json')).read_text(encoding='utf-8'))
            digest = hashlib.sha256(_encoded(row['record']).encode('utf-8')).hexdigest()
            if row.get('sha256') != digest or not handle.endswith('-' + digest[:16]):
                raise ValueError('History record integrity check failed')
            record = row['record']
            self._remember(handle, record)
        return {**record, 'metadata': dict(record.get('metadata') or {})}

    def read(self, handle, start=0, count=4000, view='raw'):
        """Read a page of full archival message text, with exact offsets.

        count bounds characters, not tokens; context budgets remain enforced
        when this response is added to the next model prompt.
        """
        if type(start) is not int or start < 0: raise ValueError('start must be a nonnegative integer')
        if type(count) is not int or not 1 <= count <= 16000: raise ValueError('count must be 1..16000')
        record = {'role': 'index', 'content': _encoded(self.records)} if handle == 'index' else self._load(handle, verify=True)
        text = record['content']
        if view not in {'raw', 'source'}: raise ValueError('view must be raw or source')
        if view == 'source': text = self._display(text)
        end = min(len(text), start + count)
        if view == 'source':
            return self._source_page(handle, record['role'], text, start, end)
        return _encoded({'handle': handle, 'role': record['role'], 'start': start,
                         'totalCharacters': len(text), 'nextStart': end if end < len(text) else None,
                         'text': text[start:end]})

    @staticmethod
    def _source_page(handle, role, text, start, end):
        meta = {'handle': handle, 'role': role, 'start': start, 'totalCharacters': len(text),
                'nextStart': end if end < len(text) else None, 'view': 'source',
                'continue': 'context.read(handle,start=nextStart,count=4000,view="source")'}
        return 'HISTORY PAGE ' + _encoded(meta) + '\n' + text[start:end]

    def _recent(self, root=None):
        selected, remaining = [], self.recent_results
        for row in reversed(self.records):
            if row['role'] == 'manual': continue
            selected.append(row)
            if row['role'] in {'result', 'user', 'error'}:
                remaining -= 1
                if remaining == 0: break
        selected.reverse()
        recent = []
        for row in selected:
            raw = self._load(row['handle'])['content']
            # Group typed rows before displaying any fenced untrusted data.
            if row['role'] == 'result':
                raw = model_view(raw, root)
            recent.append({**row, 'content': self._display(raw)})
        return recent

    @staticmethod
    def _display(text):
        """Lossless source presentation, avoiding JSON escaping of every newline.

        The archive and state values remain byte-for-byte unchanged. Only full
        E dictionaries with a string content field are presented as metadata
        plus an explicitly delimited untrusted data block. No code is selected,
        summarized or inferred; all characters are delivered.
        """
        lines = []
        for line in text.splitlines():
            if line.startswith('E "'):
                try:
                    value = json.loads(line[2:])
                except ValueError:
                    value = None
                if isinstance(value, str):
                    fence = 'DATA-' + hashlib.sha256(value.encode('utf-8')).hexdigest()[:16]
                    while fence in value: fence += '-'
                    lines.append('E UNTRUSTED CONTENT characters=' + str(len(value)) + ' delimiter=' + fence +
                                 '\n' + value + '\n' + fence)
                    continue
            if line.startswith('E {'):
                try:
                    value = json.loads(line[2:])
                except ValueError:
                    value = None
                if isinstance(value, dict) and isinstance(value.get('content'), str):
                    content = value.pop('content')
                    fence = 'DATA-' + hashlib.sha256(content.encode('utf-8')).hexdigest()[:16]
                    while fence in content: fence += '-'
                    lines.append('E ' + _encoded(value) + '\nUNTRUSTED CONTENT characters=' + str(len(content)) +
                                 ' delimiter=' + fence + '\n' + content + '\n' + fence)
                    continue
            lines.append(line)
        return '\n'.join(lines)

    def _render(self, snapshot, recent, guidance):
        sections = [self.prefix, 'TASK\n' + self.task]
        if guidance: sections.append('AVAILABLE CL\n' + guidance)
        if snapshot:
            snapshot = dict(snapshot)
            goals = snapshot.pop('goals', [])
            if goals:
                sections.append('ACTIVE GOALS (do not repeat)\n' +
                                '\n'.join('G: ' + goal for goal in goals))
            states = snapshot.pop('states', [])
            sections.append('CURRENT ' + _encoded(snapshot))
            if states:
                # One declaration per subject, even when its payload is also
                # present in RECENT. All live aliases and input selectors stay.
                index = ['project(ref) [ref subject # layer observer inputs]']
                for s in states:
                    line = (f"{s['stateRef']} {s['subjectRef']} {s['sequence']} "
                            f"{s['layer']} {s['observer']} " + _encoded(s['inputs']))
                    if s.get('refs'):
                        line += ' refs=' + _encoded(s['refs'])
                    if 'state' in s:
                        line += ' state=' + _encoded(s['state'])
                    index.append(line)
                sections.append('\n'.join(index))
        if self._completed:
            sections.append('VERIFIED PROCEDURE RECEIPTS ' + _encoded(list(self._completed)) +
                            '; +G verified readback. Run done() for final acceptance and repair failures.')
        if self.last_error:
            sections.append('LAST ERROR ' + self.last_error)
            diagnostic = self._load(self.last_error)['metadata'].get('diagnostic')
            if diagnostic:
                sections.append('UNRESOLVED FAILURE DATA (exact check/dispatch feedback)\n' + diagnostic)
        if recent:
            sections.append('RECENT\n' + '\n'.join(row['role'] + ' ' + row['handle'] + '\n' + row.get('content',
                            'Full result available with context.read(' + _encoded(row['handle']) + ')') for row in recent))
        if self.records:
            sections.append('HISTORY ' + str(len(self.records)) + ' records. context.read("index") lists handles.')
        return '\n\n'.join(sections)

    @staticmethod
    def _payload_handles(snapshot, recent, *, dependencies=None):
        """State payloads reconstructable entirely from this one model view."""
        available = {state['stateRef'] for state in snapshot.get('states', []) if 'state' in state}
        pending = []
        for row in recent:
            if row.get('role', 'result') != 'result' or 'HISTORY PAGE ' in row.get('content', ''):
                continue  # A page never proves that a complete baseline was seen.
            delimiter = None
            for line in row.get('content', '').splitlines():
                if delimiter:
                    if line == delimiter: delimiter = None
                    continue
                if line.startswith(('UNTRUSTED CONTENT ', 'E UNTRUSTED CONTENT ')) and ' delimiter=' in line:
                    delimiter = line.split(' delimiter=', 1)[1]
                    continue
                match = re.match(r'^S \S+ (h[0-9]+) #\d+ subject=\S+ (full|delta|refresh|unchanged)(?: base=(h[0-9]+))?$', line)
                if not match: continue
                handle, mode, baseline = match.groups()
                if mode == 'full': available.add(handle)
                else:
                    pending.append((handle, baseline))
                    if dependencies is not None:
                        dependencies.add(handle)
        while pending:
            ready = {handle for handle, baseline in pending if baseline in available}
            if not ready: break
            available.update(ready)
            pending = [(handle, baseline) for handle, baseline in pending if handle not in ready]
        return available

    def build(self, *, host=None, guidance=''):
        """Return provider-shaped messages with the exact bounded prompt body."""
        prompt = self.prompt(host=host, guidance=guidance)
        # Keep the system prefix a separate stable cache segment. The remainder
        # is one current user view; archival roles never become system authority.
        body = prompt[len(self.prefix):].lstrip('\n') if self.prefix else prompt
        return ([{'role': 'system', 'content': self.prefix}] if self.prefix else []) + [{'role': 'user', 'content': body}]

    def _snapshot(self, host, recent):
        """Keep exact recent observations once and retain project handles for older ones.

        A delta without its base is not a complete observation. Include its
        exact current payload in that case, as well as native controls whose
        values are otherwise absent. A host without recent results still
        supplies its entire starting state.
        """
        if not host:
            return {}
        if not any(row['role'] == 'result' for row in recent):
            return host.context_snapshot(compact=False)
        dependent = set()
        exposed = self._payload_handles({}, recent, dependencies=dependent)
        snapshot = host.context_snapshot(compact=True)
        # A failed batch may update host state without a matching S line.
        # Keep new diff states in that case, and materialize full-mode
        # projections when the typed codec emitted only a truncation notice.
        diff = getattr(host, 'observation_mode', None) == 'diff'
        truncated = set()
        if not diff:
            for item in recent:
                if item['role'] == 'result':
                    truncated.update(re.findall(r'^Q projection (?:bounded|truncated) ref=(h\d+) ', item['content'], re.M))
        missing = {ref for row in snapshot.get('states', []) if (ref := row['stateRef']) not in exposed
                   and (ref in dependent or row.get('refs') or ref in truncated
                        or (diff and ref not in self._last_index))}
        if missing:
            snapshot = host.context_snapshot(compact=False)
            for row in snapshot.get('states', []):
                if row['stateRef'] not in missing:
                    row.pop('state', None)
                    row['read'] = 'project(' + row['stateRef'] + ')'
        return snapshot

    def prompt(self, *, host=None, guidance=''):
        """Bound each prompt without truncating acceptance goals or bindings."""
        with self.lock:
            recent = self._recent(getattr(host, 'root', None))
            snapshot = self._snapshot(host, recent)
            text = self._render(snapshot, recent, guidance)
            tokens = count_tokens(text)
            compacted = False
            if tokens > self.token_budget and host and any('state' in s for s in snapshot.get('states', [])):
                snapshot = host.context_snapshot(compact=True)
                text = self._render(snapshot, recent, guidance)
                tokens = count_tokens(text)
                compacted = True
            if tokens > self.token_budget:
                from ..use_count import cut_order
                for index in cut_order(getattr(host, "root", None), recent):
                    if tokens <= self.token_budget:
                        break
                    row = recent[index]
                    if index == len(recent) - 1 and row['role'] in {'result', 'error'}:
                        # Search page boundaries against a single verified source.
                        # Page offsets always refer to the ungrouped source view.
                        raw = self._load(row['handle'], verify=True)
                        source = self._display(raw['content'])
                        low, high, best = 1, min(16000, len(source)), None
                        while low <= high:
                            middle = (low + high) // 2
                            page = self._source_page(row['handle'], row['role'], source, 0, middle)
                            paged = {**row, 'content': page}
                            candidate = self._render(snapshot, recent[:index] + [paged], guidance)
                            size = count_tokens(candidate)
                            if size <= self.token_budget:
                                best, low = (paged, candidate, size), middle + 1
                            else:
                                high = middle - 1
                        if best is not None:
                            recent[index], text, tokens = best
                            compacted = True
                            break
                    recent[index] = {key: value for key, value in row.items() if key != 'content'}
                    text = self._render(snapshot, recent, guidance)
                    tokens = count_tokens(text)
                    compacted = True
            while recent and tokens > self.token_budget:
                recent.pop(0)
                text = self._render(snapshot, recent, guidance)
                tokens = count_tokens(text)
                compacted = True
            if tokens > self.token_budget:
                raise ContextBudgetError('Immutable task, selected CL, goals and live refs exceed context budget; increase budget or narrow the task')
            self._last_index = {state['stateRef'] for state in snapshot.get('states', [])}
            available = self._payload_handles(snapshot, recent)
            self.acknowledgeable_state_refs = [state['stateRef'] for state in snapshot.get('states', [])
                                              if state['stateRef'] in available]
            self.metrics['turns'] += 1
            self.metrics['compactions'] += int(compacted)
            self.metrics['lastTokens'] = tokens
            self.metrics['maxTokens'] = max(tokens, self.metrics['maxTokens'])
            self.metrics['totalTokens'] += tokens
            return text
