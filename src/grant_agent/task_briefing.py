"""Bounded, untrusted task history before the first step; no inline indexing."""
from __future__ import annotations

from contextlib import closing
from functools import lru_cache
import json
import hashlib
from pathlib import Path
import re
import sqlite3
import threading
import time

from . import task_memory
from .cl.tokens import count_tokens
from .memory_recall import TRUST, END, data_literal, words
from .state_recovery import database_address

_BRIEFINGS = {}
_CACHE_LOCK = threading.Lock()


def brief_context(request, *, root=None):
    """Feed scoped recorded acceptance/decisions into intent_brief; no indexing."""
    if not task_memory.database_path(root).is_file():
        return []
    return [{"text": row["summary"], "done": row.get("done_means", []),
             "keep": "; ".join(str(v) for v in _decisions(row.get("decisions", [])))}
            for row in relevant_episodes(request, root=root, limit=3)]


def _stamp(path):
    try:
        stat = path.stat()
        return stat.st_mtime_ns, stat.st_ctime_ns, stat.st_size
    except OSError:
        return None


def briefing(request, paths=(), budget_tokens=900, root=None):
    """Cache only while both store and rendered source locations remain unchanged."""
    if type(budget_tokens) is not int or budget_tokens < 0:
        raise ValueError('budget_tokens must be a nonnegative integer')
    if not budget_tokens:
        return ''
    try:
        checkout, _ = _repository(str(Path(root or Path.cwd()).resolve()))
    except (OSError, ValueError):
        return ''
    database = task_memory.database_path(checkout)
    version = (_stamp(database), _stamp(Path(str(database) + '-wal')))
    key = (str(checkout), str(request), tuple(paths), budget_tokens, version)
    with _CACHE_LOCK:
        cached = _BRIEFINGS.get(key)
    if cached and time.monotonic() - cached[0] < 60 and all(_stamp(p) == stamp for p, stamp in cached[2]):
        return cached[1]
    section = _build_briefing(request, paths, budget_tokens, checkout)
    sources = []
    for value in re.findall(r'^M Look here first: (.*)$', section, re.M):
        relative = json.loads(value).split(': ', 1)[0]
        candidate = checkout / relative
        sources.append((candidate, _stamp(candidate)))
    with _CACHE_LOCK:
        if len(_BRIEFINGS) >= 32:
            _BRIEFINGS.pop(next(iter(_BRIEFINGS)))
        _BRIEFINGS[key] = (time.monotonic(), section, sources)
    return section

@lru_cache(maxsize=32)
def _repository(root):
    return task_memory.repo_identity(root)


def relevant_episodes(request, paths=(), *, root=None, limit=5):
    """Rank one coherent handoff per topic, excluding suppressed source noise."""
    from .task_loop import kind_of
    rows = task_memory.search(request, limit=32, paths=paths,
                              intent_kind=kind_of(request)[0], root=root)
    selected, seen = [], set()
    for row in rows:
        if re.match(r'(?i)^(?:stop hook feedback|checklist of asks)', row['title']):
            continue
        key = ' '.join(sorted(words(row['title'])))
        if key in seen:
            continue
        seen.add(key)
        selected.append(row)
    terms = words(request)
    if terms & {'ui', 'frontend', 'interface', 'workspace'} and terms & {'complete', 'finish', 'full', 'all', 'remaining', 'whole'}:
        # Recent audits/prototypes do not replace a product plan's acceptance.
        # Reserve one slot for a still-relevant plan when resuming broad UI work.
        plan = next((r for r in selected if r['source'] == 'plan' and r['done_means'] and r['open_items']
                     and words(r['title']) & {'ui', 'frontend', 'interface', 'workspace', 'shell', 'layout', 'redesign'}
                     ), None)
        if plan:
            selected.remove(plan)
            selected.insert(min(2, len(selected)), plan)
    return selected[:limit]


def _implementation_path(path):
    return path.startswith(('src/', 'web/', 'plugins/', 'scripts/', 'manuals/', 'docs/')) and not task_memory._private_path(path)


def _episode_files(episode, root, request):
    _, terms = task_memory.query_terms(request)
    frontend = bool(words(request) & {'ui', 'interface', 'frontend', 'layout', 'design', 'screen'})
    key_files = {f['path']: i for i, f in enumerate(episode.get('key_files', []))}
    ordered = sorted((f for f in episode['files'] if _implementation_path(f['path'])),
                     key=lambda f: (not (frontend and f['path'].startswith('web/')), -len(terms & task_memory._terms(f['path'])),
                                    key_files.get(f['path'], 100), not bool(f['symbols']), f['path']))
    usable = []
    for item in ordered[:40]:
        candidate = root / item['path']
        if candidate.is_file() and not candidate.is_symlink() and candidate.resolve().is_relative_to(root):
            preferred = next((f['symbols'] for f in episode.get('key_files', []) if f['path'] == item['path'] and f['symbols']), [])
            usable.append({**item, 'symbols': preferred or item['symbols']})
            if len(usable) == 10:
                break
    return usable


@lru_cache(maxsize=64)
def _current_symbols(path, mtime, ctime, size, indexed_digest):
    from .code_map import extract_symbols
    data = Path(path).read_bytes()
    if hashlib.sha256(data).hexdigest() == indexed_digest:
        return None  # The indexed declarations are still exactly current.
    return {s['name']: s for s in extract_symbols(path, data.decode('utf-8-sig'))}


def _literal_keys(body):
    """Top-level literal object keys, skipping strings, comments and nested values."""
    tokens = re.finditer(r'''"(?:\\.|[^"\\])*"|'(?:\\.|[^'\\])*'|//[^\n]*|/\*[\s\S]*?\*/|[{}\[\]():,]|[\w$]+''', body)
    keys, depth, candidate, expecting = [], 0, '', True
    for match in tokens:
        token = match[0]
        if token.startswith(('//', '/*')):
            continue
        if token in '{[(':
            depth += 1
        elif token in '}])':
            depth -= 1
        elif depth == 0:
            if token == ',':
                candidate, expecting = '', True
            elif token == ':' and candidate and expecting:
                keys.append(candidate)
                expecting = False
            elif expecting:
                candidate = token.strip('"\'')
    return list(dict.fromkeys(keys))


def _routing_maps(root, paths):
    """Bounded current-source context for broad UI asks; no registry/service call."""
    found = []
    for relative in paths[:6]:
        if Path(relative).suffix not in {'.jsx', '.tsx', '.js', '.ts'} or task_memory._private_path(relative):
            continue
        path = root / relative
        if path.is_symlink() or not path.resolve().is_relative_to(root) or path.stat().st_size > 300_000:
            continue
        text = path.read_text(encoding='utf-8-sig')
        for match in re.finditer(r'\b(?:export\s+)?const\s+(\w+)\s*=\s*\{([^;]{1,100000}?)\};', text, re.S):
            name = match[1]
            if not re.search(r'(?:VIEWS|TITLES|ROUTES|MODES|PAGES|SCREENS)$', name.upper()):
                continue
            keys = _literal_keys(match[2])
            if len(keys) >= 2:
                line = text.count('\n', 0, match.start()) + 1
                label = f"{relative}: {name}@{line}; {len(keys)} literal routes: {', '.join(keys[:30])}" + ('...' if len(keys) > 30 else '')
                priority = 3 if re.search(r'PANE|MODE|ROUTE', name.upper()) else 2 if 'VIEW' in name.upper() else 1
                found.append((priority, label))
    return [label for _, label in sorted(found, key=lambda item: -item[0])[:2]]


def _locations(request, episodes, root):
    """Read T3's snapshot; inspect only changed relevant files, never refresh inline."""
    from .code_map import find_symbols
    path = task_memory.database_path(root)
    repo_id = task_memory.repo_identity(root)[1]
    locations = []
    documents = []
    supporting_documents = []
    try:
        specific, expanded = task_memory.query_terms(request)
        hits = find_symbols(' '.join(sorted(specific | expanded)), 12, root=root, refresh=False)
        frontend = bool(words(request) & {'ui', 'interface', 'frontend', 'layout', 'screen'})
        if frontend:
            hits = [h for h in hits if h['path'].startswith('web/')]
        with closing(sqlite3.connect(database_address(path), uri=True, timeout=.05)) as db:
            db.row_factory = sqlite3.Row
            weighted = {}
            for episode in episodes:
                for item in _episode_files(episode, root, request):
                    entry = weighted.setdefault(item['path'], {'weight': 0, 'symbols': set()})
                    key_files = {f['path'] for f in episode.get('key_files', [])}
                    entry['weight'] += episode['score'] * (2 if item['path'] in key_files else 1)
                    entry['weight'] += episode['score'] * 4 * min(3, len((specific - {'cl', 'src', 'web', 'py', 'js'}) & task_memory._terms(item['path'])))
                    aliases = (expanded - specific) & task_memory._terms(item['path'])
                    entry['weight'] += episode['score'] * 3 * len(aliases)
                    if frontend and item['path'].startswith('web/'):
                        entry['weight'] += episode['score'] * 2
                    entry['symbols'].update(item['symbols'])
            for relative, entry in sorted(weighted.items(), key=lambda item: -item[1]['weight'])[:16]:
                touched = {'path': relative, 'symbols': sorted(entry['symbols'])}
                if Path(relative).suffix in {'.md', '.jsonl', '.json', '.toml', '.yaml', '.yml'}:
                    target = documents if specific & task_memory._terms(relative) else supporting_documents
                    target.append(relative + ': [document, line 1]')
                    continue
                names = touched['symbols']
                rows = [dict(r) for r in db.execute('SELECT * FROM symbols WHERE repo_id=? AND path=? ORDER BY line_start',
                                                   (repo_id, touched['path']))]
                matched = [r for r in rows if r['name'] in names or r['name'].split('.')[-1] in names]
                primary = [r for r in rows if r['name'] == Path(touched['path']).stem]
                named = [r for r in rows if expanded & task_memory._terms(r['name']) or specific & task_memory._terms(r.get('doc', ''))]
                chosen = list({r['name']: r for r in matched + named}.values()) or primary
                chosen.sort(key=lambda r: (-2 * (r in matched) - 3 * len(specific & task_memory._terms(r['name'])) - 2 * len(specific & task_memory._terms(r.get('doc', ''))),
                                            -len(expanded & task_memory._terms(r['name'])),
                                            -len((specific | expanded) & task_memory._terms(r.get('doc', ''))),
                                            r['name'].startswith('_'), r['line_start']))
                locations.extend(chosen[:3])
            broad_ui = bool(words(request) & {'full', 'all', 'whole', 'modes', 'complete', 'finish', 'remaining'})
            if frontend and (broad_ui or len({r['path'] for r in locations if r['path'].startswith('web/src/')}) < 2):
                # Old design episodes may name files since removed. Use current
                # React routing entry points from T3, rather than generic UI helpers.
                roots = [dict(r) for r in db.execute("""SELECT * FROM symbols WHERE repo_id=? AND path LIKE 'web/src/%'
                    AND path NOT LIKE '%/vendor/%' AND path NOT LIKE '%/generated/%'
                    AND (path LIKE '%Shell.%' OR path LIKE '%App.%' OR path LIKE '%Workspace.%' OR path LIKE '%Router.%' OR path LIKE '%Stage.%')
                    LIMIT 150""", (repo_id,))]
                roots = [r for r in roots if r['name'].split('.')[-1] == Path(r['path']).stem]
                roots.sort(key=lambda r: (-sum(weight for role, weight in {'shell': 5, 'router': 4, 'stage': 4, 'app': 3, 'workspace': 2}.items()
                                               if role in task_memory._terms(r['name'])),
                                          len(task_memory._terms(r['name'])),
                                          -len(specific & task_memory._terms(r['path'] + ' ' + r['name'])), r['path']))
                locations = roots[:4] + locations
            if not frontend:
                # Rare request terms in a recalled file are stronger than broad
                # synonyms in its helpers (e.g. paraphrase vs generic memory).
                frequencies = [(db.execute('SELECT count(*) FROM symbols_fts WHERE symbols_fts MATCH ?',
                                            ('"' + term + '"',)).fetchone()[0], term) for term in sorted(specific)[:24]]
                rare = [term for count, term in sorted(frequencies) if 0 < count <= 12][:2]
                focused = find_symbols(' '.join(rare), 8, root=root, refresh=False) if rare else []
                locations = [r for r in focused if r['path'] in weighted] + locations
            locations.extend(hits)
            metadata = {}
            for relative in dict.fromkeys(r['path'] for r in locations):
                row = db.execute('SELECT * FROM code_map_files WHERE repo_id=? AND path=?', (repo_id, relative)).fetchone()
                if row:
                    metadata[relative] = dict(row)
    except (sqlite3.Error, OSError, ValueError):
        return []
    valid, seen, per_file = [], set(), {}
    for row in locations:
        relative = row['path']
        candidate = root / relative
        if task_memory._private_path(relative) or candidate.is_symlink() or per_file.get(relative, 0) >= 2:
            continue
        try:
            candidate.resolve().relative_to(root)
            stat = candidate.stat()
            if stat.st_size > 2_000_000:
                continue
            previous = metadata.get(relative, {})
            if (previous.get('workspace'), previous.get('mtime_ns'), previous.get('ctime_ns'), previous.get('size')) == (
                    str(root), stat.st_mtime_ns, stat.st_ctime_ns, stat.st_size):
                symbol = row
            else:
                current = _current_symbols(str(candidate), stat.st_mtime_ns, stat.st_ctime_ns,
                                           stat.st_size, previous.get('digest', ''))
                symbol = row if current is None else current.get(row['name'])
        except (OSError, ValueError, SyntaxError, UnicodeError):
            continue
        if symbol and (relative, symbol['name']) not in seen:
            seen.add((relative, symbol['name']))
            per_file[relative] = per_file.get(relative, 0) + 1
            valid.append((relative, symbol['name'], symbol['line_start'], symbol.get('doc', '')))
        if len(valid) == 16:
            break
    grouped = {}
    for path, name, line, doc in valid:
        entry = grouped.setdefault(path, {'names': [], 'doc': doc})
        entry['names'].append(f'{name}@{line}')
    code = [path + ': ' + ', '.join(item['names']) + ('; source doc: ' + item['doc'][:150] if item['doc'] and sum(bool(v['doc']) for v in list(grouped.values())[:i + 1]) <= 2 else '')
            for i, (path, item) in enumerate(grouped.items())]
    if documents and not weighted.keys() - {p.split(': ', 1)[0] for p in documents + supporting_documents}:
        return documents[:4]
    if frontend:
        registries = _routing_maps(root, list(grouped))
        code = code[:1] + registries + code[1:]
    return (documents[:2] + code + supporting_documents)[:7]


def _measurements(items):
    values = []
    for item in items:
        if not isinstance(item, dict) or item.get('name') == 'requests_seen':
            continue
        value = ' '.join(str(item.get(k, '')) for k in ('name', 'value', 'unit')).strip()
        receipt = str(item.get('receipt') or '').replace('\\', '/')
        if re.fullmatch(r'[\w./:-]+\.(?:jsonl?|md|txt)', receipt):
            value += ' [' + receipt.rsplit('/', 1)[-1] + ']'
        values.append(value)
    return '; '.join(values)


def _clip(value, cap):
    return value[:cap].rsplit(' ', 1)[0] + '...' if len(value) > cap else value


def _decisions(items):
    # A past audit's authority boundary cannot constrain a subsequent build.
    transient = re.compile(r'(?i)(?:read.only source audit|only the audit report|no (?:commits|live.service|nas|sub.agents)|'
                           r'^own only\b|do not edit files|keep live.*(?:untouched|unchanged)|^keep backend Python.*untouched|test backend|respect.*editing boundary)')
    return [item for item in items if not transient.search(str(item))]


def _open_items(items, request):
    if re.search(r'(?i)\bnas\b|credential|rotate.*key', request):
        return items
    administrative = re.compile(r'(?i)(?:nas.*sync|sync.*nas|rotate.*(?:key|credential))')
    return [item for item in items if not administrative.search(str(item))]


def _artifact_refs(episodes, root):
    """Literal archived media/production references; never open the target files."""
    refs = []
    pattern = re.compile(r'''(?i)(?:[a-z]:[\\/]|(?<!\\)\\\\|(?:scratchpad|artifacts|outputs|scripts)/)[^\s<>"`]*?\.(?:mp4|webm|gif|wav|blend|mjs|py)\b''')
    try:
        with task_memory._read_database(root) as db:
            for episode in episodes:
                row = db.execute('SELECT raw_json FROM task_distillations WHERE episode_id=?', (episode['id'],)).fetchone()
                text = json.loads(row[0]).get('summary', '') if row else episode['summary']
                for match in pattern.finditer(text):
                    path = match[0]
                    if not task_memory._private_path(path) and path not in refs:
                        refs.append(path)
                if len(refs) >= 2:
                    break
    except sqlite3.OperationalError:
        pass
    return refs[:2]


def _build_briefing(request, paths=(), budget_tokens=900, root=None):
    """Compact exact o200k-bounded M data; no synchronous maintenance or model call."""
    if type(budget_tokens) is not int or budget_tokens < 0:
        raise ValueError('budget_tokens must be a nonnegative integer')
    if not budget_tokens:
        return ''
    try:
        checkout, _ = _repository(str(Path(root or Path.cwd()).resolve()))
        from .task_memory_maintenance import schedule
        schedule(checkout, 'index')
        candidates = relevant_episodes(request, paths, root=checkout, limit=12)
        episodes = candidates[:4]
        if not episodes:
            return ''
        lines = []

        def add(label, value, cap=200):
            if value in ('', None, [], {}):
                return
            if isinstance(value, list):
                value = '; '.join(str(v) for v in value)
            value = task_memory.strip_secrets(str(value))
            value = _clip(value, cap)
            line = label + ' ' + data_literal(value) + '\n'
            if count_tokens(TRUST + ''.join(lines) + line + END) <= budget_tokens:
                lines.append(line)

        add('M Task briefing:', "Scoped history: plans describe acceptance; past 'done' does not verify the current task.")
        # Locations and the strongest episode get room before weaker summaries.
        locations = _locations(request, episodes, checkout)
        for location in locations[:4]:
            add('M Look here first:', location, 420)
        if any('literal routes:' in location for location in locations):
            add('M Suggested current gate (not past proof):',
                'Use the route inventory as a checklist: inspect each implemented mode on desktop/phone, '
                'prove its real workflow and empty/loading/error states, and label unavailable screens honestly.', 230)
        if task_memory._terms(request) & {'trailer', 'film', 'cinematic', 'video', 'audio'}:
            add('M Source artifact refs (unverified):', _artifact_refs(episodes, checkout), 240)
            if any(task_memory._terms(r['title']) & {'reject', 'rejected', 'rebuild'} for r in episodes):
                add('M Artifact acceptance:', 'Earlier approval applies to its artifact/version; rejection or rebuild leaves new delivery unverified.', 130)
        touched = {f['path'] for row in episodes for f in row['files']}
        anchors = task_memory.query_terms(request)[0]
        anchors = anchors | (task_memory._terms(request) & {'harness', 'coach', 'ui', 'frontend', 'chat', 'codex', 'memory', 'release', 'laya', 'trailer', 'claude', 'mod'})
        failed = next((r for r in candidates if r['outcome'] == 'failed' and anchors & task_memory._terms(r['title'])
                       and any(f['path'] in touched for f in r['files'])), None)
        if failed:
            add('M Known trap:', failed['summary'], 120)
        for number, row in enumerate(episodes, 1):
            add('M Episode ' + data_literal(row['id']) + ':',
                f"{_clip(row['title'], 75)} | {(row['finished_at'] or row['started_at'])[:10]} | {row['outcome']} "
                f"{row['branch'][:36]} {' '.join(c[:8] for c in row['commits'][:2])} | {_clip(row['summary'], 230 if number == 1 or 'audit' in words(row['title']) else 140)}", 420)
        for number, row in enumerate(episodes, 1):
            tag = '[' + str(number) + ']'
            for key, label, cap in (('decisions', 'Keep', 140), ('done_means', 'Done meant', 160),
                                    ('open_items', 'Open', 200 if words(request) & {'ui', 'frontend', 'interface', 'workspace'} else 120)):
                value = _decisions(row[key]) if key == 'decisions' else _open_items(row[key], request) if key == 'open_items' else row.get(key)
                add('M ' + label + ' ' + tag + ':', value, cap)
            add('M Measurements ' + tag + ':', _measurements(row.get('measurements', [])), 160)
        return TRUST + ''.join(lines) + END if len(lines) > 1 else ''
    except (OSError, ValueError, sqlite3.Error):
        return ''


def receipt(section):
    return {'briefingTokens': count_tokens(section),
            'briefingEpisodes': [json.loads(value) for value in re.findall(r'^M Episode (\"(?:\\.|[^\"\\])*\"):', section, re.M)]}


def with_briefing(packet, request, *, root, paths=(), context=None, write_receipt=None, situation=None):
    """Replace only the automatic skeleton; preserve revision-bound cue claims/receipts."""
    if context is not None:
        # Send's advisory ranker may still be warming on a new chat. A cheap,
        # model-free past-work brief must not depend on that background job.
        # Fill only remaining packet space; never displace current pinned facts.
        entries = packet.get('doneBefore', [])
        existing = packet.get('section', '')
        if not entries:
            from .memory_ladder import done_before
            from .memory_recall import prompt_situation
            from .cue_memory import CueMemoryStore, MemoryRefusal
            space = min(384, max(0, packet.get('budget', 1024) - count_tokens(existing) - 8))
            intent = prompt_situation(request)['intent'][:4000]
            if space and intent.strip():  # a picture sent without words has no past work to look up
                # Recall already applied relevance, revision and token limits
                # to lessons. This remaining space is for other past work.
                brief = done_before(context, intent, budget=space, include_lessons=False)
                given = packet.get('given')
                store = CueMemoryStore(context)
                if store.revoked_since(packet['generation']) if given is None else store.outdated(given=given):
                    raise MemoryRefusal('memory_context_revoked', 'Memory changed during the past-work brief. Retry with fresh state.')
                if brief['section']:
                    section = (existing[:-len(END)] + brief['section'][len(TRUST):]
                               if existing.startswith(TRUST) and existing.endswith(END) else existing + brief['section'])
                    if count_tokens(section) <= packet.get('budget', 1024):
                        entries = brief['entries']
                        selected = packet.get('selected', []) + [
                            {'id': row['id'], 'revision': row['revision'], 'source': row['source'],
                             'observedAt': row['when'], 'freshness': 'historical', 'freshnessNote': 'past work only',
                             'why': [{'field': 'request', 'cue': 'done before brief'}]} for row in entries]
                        packet = {**packet, 'section': section, 'tokens': count_tokens(section),
                                  'selected': selected, 'doneBefore': entries}
                        if given is not None:
                            packet['given'] = given + [{'id': row['id'], 'revision': row['revision'], 'kind': 'text'} for row in entries]
        return {**packet, 'briefingTokens': count_tokens(''.join(
            line + '\n' for line in packet.get('section', '').splitlines() if line.startswith('M Done before? '))),
                'briefingEpisodes': [row['id'] for row in entries]}
    section = briefing(request, paths, root=root)
    if not section:
        return {**packet, **receipt('')}
    metadata = receipt(section)
    from .memory_recall import recall, prompt_situation
    if context is not None:
        # Generate a real projection without map records, retaining all revocation fields.
        packet = recall(context, situation or prompt_situation(request, files=list(paths)[:12]),
                        destination=context.channel, exclude_map=True, write_receipt=write_receipt)
    result = dict(packet)
    existing = result.get('section', '')
    if existing.startswith(TRUST) and existing.endswith(END):
        section = section[:-len(END)] + existing[len(TRUST):]
    elif existing:
        section += existing
    result.update(section=section, tokens=count_tokens(section), **metadata)
    return result
