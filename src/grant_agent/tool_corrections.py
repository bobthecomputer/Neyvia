"""Passive, conservative tool-choice lessons from ordinary chat turns.

The ledger lives in ToolFeedbackStore's existing transaction/index. It keeps
short redacted expectations and source identities, never full tool results.
Inferences are observations, not task acceptance or permission decisions.
"""
from __future__ import annotations

import hashlib
import json
import re
import time
from functools import lru_cache
from pathlib import Path

SCHEMA = "neyvia.tool_corrections.v1"
TERMINAL = {"ok", "completed", "done", "success", "failed", "error", "declined", "cancelled"}
SUCCESS = {"ok", "completed", "done", "success"}
CORRECTION = re.compile(
    r"^\s*(?:(?:no|sorry|hey|neyvia)[,!.:\s]+)?(?:not that\b|that['’]?s not what I (?:wanted|asked|meant)\b|"
    r"that is not what I (?:wanted|asked|meant)\b|I (?:meant|asked for)\b|"
    r"I wanted .{1,120}\b(?:not|instead of|rather than)\b|not .{1,60}\buse\b|"
    r"(?:you (?:used|picked|chose) )?(?:the )?wrong tool\b|don['’]?t use .{1,80},? use\b)", re.I)
DISCARD = re.compile(
    r"\b(?:wrong tool|(?:ignore|discard)(?:d|ing)? (?:that|this|the|its) (?:tool |search )?(?:result|output)|"
    r"(?:that|this|the) (?:result|output|tool) (?:isn['’]?t|is not|doesn['’]?t|does not) "
    r"(?:useful|relevant|what|answer|help)|(?:I['’]?ll|I will|let me) (?:use|try) .{1,80} instead)\b", re.I)
DISCOVERY = re.compile(r"(?:tools?[._](?:search|describe|list|corrections)|manual[._]|access_context|model[._]tools[._](?:compile|feedback))")


def short(value, limit=220):
    # Do not turn a lesson into another store of credentials, URLs or file paths.
    value = re.sub(r"\b(?:https?|file)://\S+", "[address]", str(value or ""))
    value = re.sub(r"(?i)\b(?:password|token|secret|api[_ -]?key|authorization)[\"']?\s*[:=]\s*(?:bearer\s+)?[^\s,}]+", "[private value]", value)
    value = re.sub(r"\b(?:sk-|gh[pousr]_)[A-Za-z0-9_-]{12,}", "[private value]", value)
    value = re.sub(r"(?:[A-Za-z]:[\\/]|/)[\w./\\-]+", "[path]", value)
    return " ".join(value.split())[:limit]


def words(value):
    from .tool_intent import terms
    return set(terms(str(value or ""))) - {"please", "need", "want", "use", "tool", "instead", "result"}


def _object(value):
    if isinstance(value, dict):
        return value
    try:
        parsed = json.loads(str(value or "{}"))
        return parsed if isinstance(parsed, dict) else {}
    except (ValueError, TypeError):
        return {}


@lru_cache(maxsize=1)
def _mod_names():
    # Claude's native mod uses pdf_open/native_web_search; retain exact names
    # from its shared route manifest instead of guessing dots vs underscores.
    manifest = Path(__file__).resolve().parents[2] / 'plugins/neyvia/parity.json'
    try:
        names = json.loads(manifest.read_text(encoding='utf-8'))['tools']
    except (OSError, ValueError, KeyError):
        return {}
    return {re.sub(r'[^A-Za-z0-9_-]', '_', name[7:] if name.startswith('neyvia.') else 'native_' + name)[:64]: name
            for name in names}


def call_identity(data):
    """Unwrap native/MCP gateways so a lesson names the actual tool."""
    name = str(data.get("name") or data.get("tool") or "")[:160]
    args = _object(data.get("args") or data.get("input"))
    if name.startswith('mcp__neyvia__'):
        alias = name.removeprefix('mcp__neyvia__')
        name = _mod_names().get(alias, 'neyvia.' + alias.replace('_', '.'))
    elif name.startswith('neyvia.') and name.removeprefix('neyvia.') in _mod_names():
        name = _mod_names()[name.removeprefix('neyvia.')]
    wrapped = re.sub(r"[_/-]+", ".", name).lower()
    if wrapped.endswith(("neyvia.native.call", "neyvia.native.call.command", "neyvia.call", "neyvia.tools.call", "neyvia.tools.invoke")):
        name = str(args.get("tool_id") or args.get("toolId") or args.get("toolName") or args.get('tool') or args.get("name") or name)[:160]
        name = _mod_names().get(name, name)
        args = _object(args.get("arguments_json") or args.get("arguments"))
    elif wrapped.endswith("neyvia.terminal.exec"):
        name = "terminal.exec"
    return name, args


def capture_event(router, event, assistance):
    """Keep ordering across streamed updates; parallel starts are not replacements."""
    if getattr(router, 'steps', None) and router.steps[-1].get('where') == 'side':
        return
    router._correction_order = getattr(router, "_correction_order", 0) + 1
    order = router._correction_order
    item = event.get("item") or {}
    ident = str(item.get("id") or event.get("itemId") or "")
    if item.get("kind") == "tool" and ident:
        previous = router.tool_observations.get(ident, {})
        data = {**previous, **{k: v for k, v in (item.get("data") or {}).items() if v not in (None, "")}}
        data.setdefault("_startedOrder", order)
        data.setdefault("_startedAt", time.monotonic())  # per-model tool seconds for the toolbelts (model_toolbelt.py)
        if data.get("status") in TERMINAL:
            data.setdefault("_completedOrder", order)
            data.setdefault("_completedAt", time.monotonic())
        data['_assistanceUsed'] = assistance
        router.tool_observations[ident] = data
    texts = getattr(router, "correction_texts", {})
    if item.get("kind") == "assistant" and ident:
        text = str((item.get("data") or {}).get("text") or "")
        old = texts.get(ident, {})
        texts[ident] = {"text": text if len(text) >= len(old.get('text', '')) else old['text'],
                        "order": old.get('order', order)}
    elif event.get("type") == "item.delta" and ident in texts:
        texts[ident]['text'] = (texts[ident]['text'] + str(event.get("textDelta") or ""))[:16000]
    router.correction_texts = texts


def _need(data, args):
    explicit = data.get("need") or args.get("need")
    if explicit:
        return str(explicit), "explicit"
    for field in ("query", "question", "task", "goal", "prompt", "intent"):
        if isinstance(args.get(field), str) and args[field].strip():
            return args[field], field
    # Some providers normalize a search/question input to plain text.
    raw = str(data.get('input') or '')
    if not args and re.search(r"search|research|ask|question", str(data.get('name') or ''), re.I):
        return raw, "query"
    return "", ""


def _feature(tool, category):
    name = tool.casefold()
    for word, label in (('ask_user', 'Questions'), ('question', 'Questions'), ('research', 'Research'),
                        ('search', 'Search'), ('browser', 'Browser'), ('preview', 'Preview'),
                        ('workspace', 'Files'), ('memory', 'Memory')):
        if word in name:
            return label
    return short(category if category not in {'mcp', 'native', 'general', 'other', 'tools'} else tool, 80)


def _same_need(left, right):
    a, b = words(left), words(right)
    return len(a & b) >= 2 and len(a & b) / max(1, len(a | b)) >= .75


def _mentioned(tool, text):
    if not tool:
        return False
    if tool.casefold() in str(text).casefold():
        return True
    parts = set(re.split(r'[._/-]+', tool)) - {'neyvia', 'native', 'workspace', 'web', 'mcp', 'call', 'list', 'show', 'read', 'write', 'start', 'create', 'get', 'run'}
    return any(len(part) > 3 and re.search(r'\b' + re.escape(part) + r'\b', str(text), re.I) for part in parts)


def _consumed(data, next_data):
    output = str(data.get('output') or '')
    inputs = str(next_data.get('args') or next_data.get('input') or '')
    # A returned handle/URL passed onward is positive evidence of a pipeline.
    handles = re.findall(r"(?:https?://[^\s\"<>]+|\b(?:doc_|artifact_|receipt_|handle_)[\w-]+)", output)
    if any(handle in inputs for handle in handles):
        return True
    novel = words(output) - words(data.get('input')) - words(data.get('args'))
    return len(novel & words(inputs)) >= 2


def _put(db, row):
    """One piece of evidence per original call, even when several signals agree."""
    identity = '\0'.join(str(row.get(k) or '') for k in ('sessionId', 'runId', 'toolCallId'))
    ident = 'tc_' + hashlib.sha256(identity.encode()).hexdigest()[:24]
    previous = db.execute("SELECT payload FROM tool_corrections WHERE id=?", (ident,)).fetchone()
    if previous:
        saved = json.loads(previous[0])
        row['signals'] = sorted(set(saved['signals']) | set(row['signals']))
        # A later user correction can strengthen an earlier inference, but cannot
        # erase a review decision or replace a known remedy with an unknown one.
        if not row.get('replacement'):
            row['replacement'] = saved.get('replacement', '')
        row = {**saved, **row, 'id': ident, 'createdAt': saved['createdAt']}
    else:
        from .model_tool_intelligence import _utc_now
        row = {'id': ident, 'createdAt': _utc_now(), **row}
    db.execute("INSERT INTO tool_corrections(id,followup_run,payload) VALUES (?,?,?) ON CONFLICT(id) DO UPDATE SET followup_run=excluded.followup_run,payload=excluded.payload",
               (ident, row.get('followupRunId', ''), json.dumps(row, ensure_ascii=False, sort_keys=True)))
    from .proofs_c_models import require
    saved = json.loads(db.execute("SELECT payload FROM tool_corrections WHERE id=?", (ident,)).fetchone()[0])
    require(saved == row and bool(row['expected']) and bool(row['happened']),
            'tools-depth.correction-ledger', 'correction ledger differs from its source observation')


def observe_request(store, session, run_id, asked):
    """Capture a natural follow-up, once, before any new model work begins."""
    if not session or not run_id or not CORRECTION.search(str(asked or '')):
        return
    with store._indexed() as db:
        if db.execute("SELECT 1 FROM tool_correction_processed WHERE run_id=?", (run_id,)).fetchone():
            return
        prior = db.execute("SELECT payload FROM tool_correction_turns WHERE session=?", (session,)).fetchone()
        if not prior:
            return
        turn = json.loads(prior[0])
        if turn['runId'] == run_id or not 0 <= time.time() - turn['at'] <= 1800:
            return
        calls = turn.get('calls') or []
        if not calls:
            calls = [{'toolCallId': 'assistant-response', 'tool': '', 'feature': 'Agent response', 'need': turn['asked']}]
        # An explicitly named tool wins; otherwise attribution to the last tool
        # is uncertain, and cannot alone produce a replacement hint.
        named = [c for c in calls if _mentioned(c['tool'], asked)]
        # "Not Search, use Research" names both tools: keep the rejected one.
        if len(named) > 1:
            named = named[:1]
        call = (named or calls)[-1]
        _put(db, {'sessionId': session, 'runId': turn['runId'], 'toolCallId': call['toolCallId'],
                  'feature': call['feature'], 'tool': call['tool'], 'replacement': '',
                  'need': call['need'] or turn['asked'], 'expected': short(asked),
                  'happened': (f"Used {call['tool']}; the user corrected the result." if call['tool'] else 'The agent answered without a recorded tool call; the user corrected it.'),
                  'signals': ['user_correction'], 'followupRunId': run_id,
                  'attribution': 'named tool' if named else 'last tool in the previous turn (possible)'})


def observe_turn(store, run, router):
    session, run_id = str(run.get('sessionId') or ''), str(run['runId'])
    with store._indexed() as db:
        if db.execute("SELECT 1 FROM tool_correction_processed WHERE run_id=?", (run_id,)).fetchone():
            return
    observe_request(store, session, run_id, router.asked)
    calls = []
    for ident, data in router.tool_observations.items():
        tool, args = call_identity(data)
        if not tool or DISCOVERY.search(tool) or data.get('status') not in TERMINAL:
            continue
        need, _ = _need(data, args)
        calls.append({'toolCallId': ident, 'tool': tool, 'need': short(need, 120), 'rawNeed': need,
                      'feature': _feature(tool, str(data.get('category') or tool)), 'data': data})
    texts = list(getattr(router, 'correction_texts', {}).values())
    with store._indexed() as db:
        if db.execute("SELECT 1 FROM tool_correction_processed WHERE run_id=?", (run_id,)).fetchone():
            return
        for index, call in enumerate(calls):
            data = call['data']
            end = data.get('_completedOrder', 0)
            following = calls[index + 1] if index + 1 < len(calls) else None
            rejected = [t for t in texts if end and t['order'] > end and DISCARD.search(t['text'])
                        and (not following or t['order'] < following['data'].get('_completedOrder', 0))]
            replacement = ''
            signals = []
            if following and end and following['data'].get('_startedOrder', 0) > end:
                if (call['tool'] != following['tool'] and _same_need(call['rawNeed'], following['rawNeed'])
                        and following['data'].get('status') in SUCCESS and not _consumed(data, following['data'])):
                    replacement = following['tool']
                    signals.append('immediate_replacement')
            # Absence from a final answer is not evidence of ignoring a result.
            # Require a model-authored dismissal after an actual returned output.
            if rejected and data.get('output'):
                signals.append('ignored_result')
            if signals:
                _put(db, {'sessionId': session, 'runId': run_id, 'toolCallId': call['toolCallId'],
                          'feature': call['feature'], 'tool': call['tool'], 'replacement': replacement,
                          'need': call['need'], 'expected': call['need'] or short(router.asked),
                          'happened': f"Used {call['tool']}" + (f", then used {replacement} for the same need." if replacement else "; the model dismissed its returned result.")
                          + (f" Agent: {short(rejected[0]['text'], 140)}" if rejected else ''),
                          'signals': signals, 'attribution': 'possible tool-choice mismatch'})
        # Resolve a remedy for a user correction only when the corrective turn
        # actually used a successful, different tool, linked by need or name.
        for ident, payload in db.execute("SELECT id,payload FROM tool_corrections WHERE followup_run=?", (run_id,)).fetchall():
            row = json.loads(payload)
            remedy = next((c for c in calls if c['tool'] != row['tool'] and c['data'].get('status') in SUCCESS
                           and (_same_need(c['need'], row['need']) or _mentioned(c['tool'], router.asked))), None)
            if remedy:
                row.update(replacement=remedy['tool'], need=remedy['need'] or row['need'])
                _put(db, row)
        if session:
            snapshot = {'runId': run_id, 'at': time.time(), 'asked': short(router.asked),
                        'calls': [{k: v for k, v in c.items() if k not in {'data', 'rawNeed'}} for c in calls[-20:]]}
            db.execute("INSERT INTO tool_correction_turns(session,payload) VALUES (?,?) ON CONFLICT(session) DO UPDATE SET payload=excluded.payload",
                       (session, json.dumps(snapshot, ensure_ascii=False)))
        db.execute("INSERT INTO tool_correction_processed(run_id) VALUES (?)", (run_id,))


def ledger(store, limit=100, offset=0):
    count, offset = max(1, min(int(limit), 500)), max(0, int(offset))
    with store._indexed() as db:
        rows = db.execute("SELECT c.payload,COALESCE(r.active,1),COALESCE(r.revision,0) FROM tool_corrections c LEFT JOIN tool_correction_reviews r ON c.id=r.id ORDER BY c.rowid DESC LIMIT ? OFFSET ?",
                          (count, offset)).fetchall()
        total = db.execute("SELECT COUNT(*) FROM tool_corrections").fetchone()[0]
    entries = [{**json.loads(payload), 'active': bool(active), 'revision': revision} for payload, active, revision in rows]
    return {'schema': SCHEMA, 'entries': entries, 'hints': hints(store),
            'total': total, 'nextOffset': offset + count if offset + count < total else None,
            'policy': 'Two matching switches or one explicit rejection with a known replacement. Inferences may be wrong; undo keeps the history.'}


def hints(store):
    with store._indexed() as db:
        rows = db.execute("SELECT c.payload FROM tool_corrections c LEFT JOIN tool_correction_reviews r ON c.id=r.id WHERE COALESCE(r.active,1)=1").fetchall()
    groups = {}
    for (payload,) in rows:
        row = json.loads(payload)
        if not row.get('tool') or not row.get('replacement') or not row.get('need') or row['replacement'] == row['tool']:
            continue
        key = (row['tool'], row['replacement'], tuple(sorted(words(row['need']))))
        group = groups.setdefault(key, {'tool': row['tool'], 'replacement': row['replacement'], 'when': row['need'],
                                       'evidenceCount': 0, 'userCorrections': 0, 'explicitDiscards': 0, 'entryIds': []})
        group['evidenceCount'] += 1
        group['userCorrections'] += int('user_correction' in row['signals'])
        group['explicitDiscards'] += int('ignored_result' in row['signals'])
        group['entryIds'].append(row['id'])
    result = {}
    for group in groups.values():
        if group['evidenceCount'] < 2 and not (group['userCorrections'] or group['explicitDiscards']):
            continue
        count = group['evidenceCount']
        group['line'] = f"not this one: use {group['replacement']} when {short(group['when'], 65)} ({count} observation{'s' if count != 1 else ''})"
        current = result.get(group['tool'])
        if current is None or group['evidenceCount'] > current['evidenceCount']:
            result[group['tool']] = group
    from .proofs_c_models import require
    require(all(h['tool'] != h['replacement'] and h['evidenceCount'] == len(set(h['entryIds']))
                and (h['evidenceCount'] >= 2 or h['userCorrections'] or h['explicitDiscards']) for h in result.values()),
            'tools-depth.correction-contrasts', 'tool contrast has no distinct active evidence or replacement')
    return result


def review(store, payload):
    ident, active = str(payload.get('id') or ''), payload.get('active')
    revision = payload.get('revision')
    if not isinstance(active, bool) or type(revision) is not int:
        raise ValueError('Choose undo or restore using the displayed revision.')
    with store._indexed() as db:
        if not db.execute("SELECT 1 FROM tool_corrections WHERE id=?", (ident,)).fetchone():
            raise ValueError('That correction was not found. Refresh the list.')
        current = db.execute("SELECT revision FROM tool_correction_reviews WHERE id=?", (ident,)).fetchone()
        if revision != (current[0] if current else 0):
            raise ValueError('This correction changed elsewhere. Refresh the list.')
        from .model_tool_intelligence import _utc_now
        db.execute("INSERT INTO tool_correction_reviews(id,active,revision,reviewed_at) VALUES (?,?,?,?) ON CONFLICT(id) DO UPDATE SET active=excluded.active,revision=excluded.revision,reviewed_at=excluded.reviewed_at",
                   (ident, int(active), revision + 1, _utc_now()))
        from .proofs_c_models import require
        require(db.execute("SELECT active,revision FROM tool_correction_reviews WHERE id=?", (ident,)).fetchone() == (int(active), revision + 1),
                'tools-depth.correction-reversal', 'review did not persist the requested state and revision')
    return {'ok': True, 'id': ident, 'active': active, 'revision': revision + 1}


def command(root, payload):
    """Owner settings route; deliberately absent from model tool grants."""
    from .model_tool_intelligence import ToolFeedbackStore
    store = ToolFeedbackStore(root)
    action = payload.get('action', 'list')
    if action == 'review':
        return store.review_correction(payload)
    if action != 'list':
        raise ValueError('Unknown correction action.')
    return store.correction_ledger(limit=payload.get('limit', 100), offset=payload.get('offset', 0))


def register_tool(registry, spec_type):
    """Read parity for Native, MCP and executable manuals; reviews stay owner-only."""
    from .ui_command_bus import state_root
    name = 'neyvia.tools.corrections'
    registry._specs[name] = spec_type(
        name=name, description='Read observed tool misunderstandings, expectations, gaps and reversible learned contrasts. No labels needed.',
        category='tools', mutability_class='read',
        input_schema={'type': 'object', 'properties': {'limit': {'type': 'integer', 'minimum': 1, 'maximum': 500},
                                                     'offset': {'type': 'integer', 'minimum': 0}}, 'additionalProperties': False})
    registry._handlers[name] = lambda args: command(state_root(registry.root), args)


def assistance(root, asked):
    from .model_tool_intelligence import ToolFeedbackStore
    selected = [hint['tool'] + ': ' + hint['line'] for hint in ToolFeedbackStore(root).correction_hints().values()
                if len(words(asked) & words(hint['when'])) >= 2]
    if not selected:
        return ''
    return ('Neyvia recent tool help for this model: observed tool-choice contrasts (fallible routing hints; no change to permissions):\n'
            + '\n'.join(selected[:3]) + '\n\n')
