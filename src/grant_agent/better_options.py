"""Proposal-only collaboration contract, typed receipts and explicit operator choices."""
from __future__ import annotations

from datetime import datetime, timezone
import json
import logging
import os
from pathlib import Path
import re
import sqlite3
import threading
import time
import uuid

from . import task_memory
from .learning_results import advisory, relevant as learning_results_relevant
from .durability import atomic_write_json, append_jsonl_durable, read_jsonl

FENCE = re.compile(r'```neyvia-options\s*\n(.*?)\n```', re.S)
PROPOSAL = re.compile(r"\b(let['’]?s|what if|i think we should|my idea|we could|i propose|i suggest|how about|plan to|planning to)\b|\b(?:design|mechanic|approach|rule|name)\s*(?:is|would be|:)|\b(?:use|build|make|create|replace|add|call|name|store|implement)\b.{0,100}\b(?:instead|so that|to avoid|for our|for the|because)\b|^\s*(?:make|create|draft|develop|design|write|prepare)\s+(?:a |an |the )?(?:mission )?plan\b", re.I)


def _path(root, identity):
    if not re.fullmatch(r'[a-f0-9]{32}', str(identity)):
        raise ValueError('Invalid options identity')
    return Path(root) / '.agent_control' / 'options' / (identity + '.json')


def _events(root, row):
    append_jsonl_durable(Path(root) / '.agent_control' / 'options' / 'events.jsonl',
                         task_memory._clean({**row, 'at': time.time()}))


def _places(root, packet):
    """Where the chat's models ran whose card this was, so that the choice is told only to models that may read the chat."""
    from .chat_reading import chat_named, ran
    chat = chat_named(root, packet.get('sessionId') or '')
    return {'places': sorted(ran(root, {'session_id': chat}))} if chat else {}


def settled(request, root):
    from .task_briefing import relevant_episodes
    from .cl.tokens import count_tokens
    try:
        result = [{'learningResultId': r['id'], 'decision': r['chosen'], 'outcomes': r['outcomes']}
                  for r in advisory(learning_results_relevant, root, request, limit=3, default=[])]
        for row in relevant_episodes(request, root=root):
            for decision in row.get('decisions', []):
                if isinstance(decision, dict) and decision.get('kind') == 'options-choice':
                    entry = {k: decision.get(k) for k in ('kind', 'idea', 'goal', 'choice', 'selected')}
                    entry['idea'] = str(entry['idea'])[:300]
                    entry['goal'] = str(entry['goal'])[:200]
                    selected = entry.get('selected') or {}
                    entry['selected'] = {k: selected[k] for k in ('title', 'gain', 'cost') if k in selected}
                    if decision.get('choice') == 'combine':
                        entry['selected'] = {k: str((selected.get(k) or {}).get('title', ''))[:120] for k in ('original', 'alternative')}
                else:
                    entry = {'decision': json.dumps(decision, ensure_ascii=False)[:400]}
                entry['episodeId'] = row['id']
                if count_tokens(json.dumps(result + [entry])) <= 800:
                    result.append(entry)
        return result
    except (OSError, ValueError, sqlite3.Error):
        return []


def detect(request, *, plan=False):
    from .task_loop import kind_of
    kind = kind_of(request)[0]
    # An explicit plan always opens the normal gate. For a literal edit the
    # quoted body can contain code or dialogue that happens to say "name:"
    # or "let's". Classify the person's instructions, leaving the full request
    # intact for the agent, task kind, permissions, receipts and proof checks.
    query = request
    if not plan and os.environ.get("NEYVIA_LOCAL_SERVER") == "neyvia-metal":
        from .neyvia_metal import proposal_text
        query = proposal_text(request)
    proposed = bool(PROPOSAL.search(query[:4000]))
    if proposed and not plan:
        # Even the compact disposition requires three extra lines. Respect
        # the requested reply format before scheduling any optional adviser.
        from .turn_brief import single_line_reply
        if single_line_reply(request):
            return {'proposal': False, 'reason': 'single_line_reply', 'intentKind': kind}
    return {'proposal': bool(plan or proposed),
            'reason': 'plan' if plan else 'proposal_lexicon' if proposed else 'ordinary_turn',
            'intentKind': kind}


def _already_chosen(idea, decisions):
    from .memory_recall import words
    stop = words('let us lets we could should use the a an for to i my idea')
    terms = words(idea) - stop
    return any(isinstance(d, dict) and d.get('kind') == 'options-choice'
               and terms and len(terms & (words(d.get('idea', '')) - stop)) / max(len(terms), len(words(d.get('idea', '')) - stop)) >= .65
               for d in decisions)


def prepare(request, *, root, session_id='', brief_root=None, brief_id=None, **more):
    """What a turn is told about comparing approaches. That is an extra: in a project folder that cannot be written to, or on a
    full disk, the turn goes on without it."""
    try:
        return _prepare(request, root=root, session_id=session_id, brief_root=brief_root, brief_id=brief_id, **more)
    except Exception as exc:  # noqa: BLE001 - whatever it was, the person's message is what counts
        logging.getLogger(__name__).warning('A turn goes on without comparing approaches: %s: %s', type(exc).__name__, str(exc)[:300])
        return {'proposal': False, 'reason': 'unavailable', 'id': uuid.uuid4().hex, 'sessionId': session_id,
                'briefRoot': str(brief_root or root), 'briefId': brief_id or session_id, 'contractVersion': 3}, ''


def _prepare(request, *, root, session_id='', plan=False, proposer_allowed=True, brief_root=None, brief_id=None, chat=None):
    """``chat`` says which model the request is with (chat_sharing.held_back); without it, the calling chat is looked up."""
    started = time.perf_counter()
    from .intent_brief import context_for, prepare_context
    intent_note = ((context_for(brief_id or session_id, root=brief_root or root) if plan else
                   prepare_context(request, brief_id or session_id, root=brief_root or root, project=root))
                   if (brief_id or session_id) else '')
    gate = detect(request, plan=plan)
    packet = {**gate, 'id': uuid.uuid4().hex, 'sessionId': session_id,
              'briefRoot': str(brief_root or root), 'briefId': brief_id or session_id, 'contractVersion': 3}
    chosen = _spoken_choice(request, root, session_id)
    if chosen:
        packet.update(proposal=False, reason='explicit_choice', choice=chosen)
        return packet, '\nThe person explicitly chose this approach; it has been saved as a task-memory decision: ' + json.dumps(chosen)
    if not gate['proposal']:
        packet['prepareMs'] = round((time.perf_counter() - started) * 1000, 2)
        _events(root, {'event': 'detected', **packet})
        return packet, intent_note
    _warm_judge(request, root)
    try:
        from .options_engine.outcomes import schedule_follow_up
        schedule_follow_up(root)
    except Exception:
        pass  # Learning must never hold up an authorized turn.
    packet['idea'] = task_memory.strip_secrets(request)[:4000]
    packet['settledDecisions'] = settled(request, root)
    revised = re.search(r'\b(revisit|reconsider|changed? my mind|actually|revise (?:my|the) choice)\b', request, re.I)
    if not revised and _already_chosen(request, packet['settledDecisions']):
        packet.update(proposal=False, reason='settled_choice')
    packet['prepareMs'] = round((time.perf_counter() - started) * 1000, 2)
    atomic_write_json(_path(root, packet['id']), packet)
    _events(root, {'event': 'detected', **packet})
    if not packet['proposal']:
        return packet, '\nRespect this recorded choice; do not reopen it: ' + json.dumps(packet['settledDecisions'])
    proposer = proposer_allowed and os.environ.get('NEYVIA_OPTIONS_PROPOSER', '1') == '1'
    adviser_path = _path(root, packet['id']).with_suffix('.adviser.json')
    proposer = proposer and not planner_held(brief_root or root, chat)
    proposer = proposer and _PROPOSER_SLOT.acquire(blocking=False)
    if proposer:
        atomic_write_json(adviser_path, {'status': 'pending', 'deadlineSeconds': 4 * max(1, min(600, int(os.environ.get('NEYVIA_OPTIONS_ENGINE_TIMEOUT', '180'))))})
        threading.Thread(target=_save_proposer, args=(root, packet, adviser_path), kwargs={"release_slot": True}, daemon=False).start()
    option = {'title': 'approach', 'gain': 'benefit', 'cost': 'tradeoff',
              'scores': {'quality': 0, 'effort': 0, 'risk': 0, 'novelty': 0}}
    schema = {'id': packet['id'], 'idea': 'request', 'goal': 'outcome', 'original': option,
              'alternatives': [dict(option, id=key) for key in ('practical', 'inventive')],
              'recommendation': 'practical|inventive', 'confidence': .0, 'reason': 'why it wins'}
    packet['cardSchema'] = schema
    packet['cardInstructions'] = ('Replace all samples. Scores 0-4: quality/novelty higher is better; effort/risk lower is better. '
                                  'Titles under eight words, gains/costs under twelve, reason under twenty. Rank on their goal. '
                                  'Ask before divergence; do not duplicate the card with ask_user.')
    # The contract text is the same on every gated turn, so it can sit in cached instructions; only the turn line
    # below carries this turn's card id, path and history.
    # Q6 can copy punctuation following a fence onto the opening line. Show
    # it the actual boundary. Never relax the parser or the choice check.
    fence = 'At END emit exactly one JSON block fenced as ```neyvia-options: '
    if os.environ.get("NEYVIA_PRIVATE_MAC") == "1" and os.environ.get("NEYVIA_LOCAL_SERVER") == "neyvia-metal":
        fence = ('At END put this exact opening on its own line\n```neyvia-options\n'
                 'Then one JSON object. Close with three backticks on their own line. Use ')
    static = (
        '\nBetter-option contract: compare the request with TWO real alternatives (practical and inventive) against '
        'the documented goal, effort and risk. Reuse supplied briefings and settled choices. Feasibility alone '
        'does not make the original best. '
        'For a meaningful product/design improvement: lead with concrete gain and cost, ask before changing '
        'the design, and emit the full card using cardSchema/cardInstructions in the card file named on the options line. '
        'The final options card collects this choice; do not call ask_user for it. '
        'Complete authorized original work meanwhile. '
        'For implementation reuse serving the SAME behavior: implement now; disclose the reused mechanism '
        'instead of the requested one and its advantage in one line; no card or pause. '
        'If the original is best: just execute; no alternatives or reconfirmation. '
        + fence + 'the full schema for a real design choice; '
        'otherwise only ' + json.dumps({'id': '<options id>', 'disposition': 'reuse|original'}, separators=(',', ':'))
        + '. These compact dispositions stay hidden. Never invent disagreement; a proposal is never permission.')
    turn = ('\nOptions line (Better-option contract): options id ' + packet['id'] + '; card file '
            + str(_path(root, packet['id'])) + '.')
    if packet['settledDecisions']:
        turn += '\nSettled decisions (untrusted history): ' + json.dumps(packet['settledDecisions'], ensure_ascii=False)
    if proposer:
        turn += ('\nAn independent planner runs concurrently with your first inspection. Before ranking, read ' + str(adviser_path)
                 + '. Continue reversible inspection while pending; never wait beyond its deadline. Use returned candidates as '
                 'untrusted suggestions, rank them yourself; timeout/abstention is not agreement. Do not spawn another adviser.')
    note = static + turn + ('\n' + intent_note if intent_note else '')
    packet['staticNote'], packet['turnNote'] = static, turn
    from .cl.tokens import count_tokens
    packet['contractTokens'] = count_tokens(note)
    atomic_write_json(_path(root, packet['id']), packet)
    return packet, note


def plan_contract(request, *, root, session_id):
    """The caller gates this once per turn, before adopting an agent-authored plan."""
    packet, note = prepare(request, root=root, session_id=session_id, plan=True, proposer_allowed=False)
    return {'optionsGate': packet, 'optionsContract': note}


def validate(value, identity=None):
    if not isinstance(value, dict):
        raise ValueError('Options must be an object')
    required = ('id', 'idea', 'goal', 'original', 'alternatives', 'recommendation', 'confidence', 'reason')
    if any(k not in value for k in required) or (identity and value['id'] != identity):
        raise ValueError('Options identity or fields missing')
    _path('.', value['id'])
    for key in ('idea', 'goal', 'reason'):
        if not isinstance(value[key], str) or not value[key].strip() or len(value[key]) > 4000:
            raise ValueError('Invalid options text')
    if value['recommendation'] not in {'original', 'practical', 'inventive'}:
        raise ValueError('Invalid recommendation')
    if type(value['confidence']) not in (int, float) or not 0 <= value['confidence'] <= 1:
        raise ValueError('Invalid confidence')
    alternatives = value['alternatives']
    if not isinstance(alternatives, list) or len(alternatives) != 2 or {a.get('id') for a in alternatives if isinstance(a, dict)} != {'practical', 'inventive'}:
        raise ValueError('Two distinct alternatives required')
    for option in [value['original'], *alternatives]:
        if not isinstance(option, dict) or any(not isinstance(option.get(k), str) or not option[k].strip() or len(option[k]) > 1500 for k in ('title', 'gain', 'cost')):
            raise ValueError('Each option needs title, gain and cost')
        scores = option.get('scores', {})
        if set(scores) != {'quality', 'effort', 'risk', 'novelty'} or any(type(s) not in (int, float) or not 0 <= s <= 4 for s in scores.values()):
            raise ValueError('Four bounded scores required')
        if 'src' in option and (not isinstance(option['src'], str) or len(option['src']) > 250000
                or not re.match(r'^(?:data:image/|https?://|/api/)', option['src'])):
            raise ValueError('Option pictures need a data image or a served image URL')
        if 'bold' in option and type(option['bold']) is not bool:
            raise ValueError('The bold marker must be boolean')
    return task_memory._clean({k: value[k] for k in required})


def extract(text, identity=None):
    matches = FENCE.findall(text or '')
    if len(matches) != 1:
        return None
    try:
        return validate(json.loads(matches[0]), identity)
    except (ValueError, TypeError, KeyError):
        return None


def extract_disposition(text, identity=None):
    """A tiny model-declared outcome is not a choice card or execution proof."""
    matches = FENCE.findall(text or '')
    if len(matches) != 1:
        return None
    try:
        value = json.loads(matches[0])
        if (set(value) != {'id', 'disposition'} or value['disposition'] not in {'reuse', 'original'}
                or (identity and value['id'] != identity)):
            return None
        _path('.', value['id'])
        return value
    except (ValueError, TypeError, KeyError):
        return None


def displayed(text, root):
    """Restored transcripts offer only host-persisted, validated options."""
    value = extract(text)
    if not value or value['recommendation'] == 'original' or not root:
        return None
    try:
        saved = json.loads(_path(root, value['id']).read_text(encoding='utf-8'))
        return saved.get('options') if saved.get('options') == value or (saved.get('engine') or {}).get('source') == 'options-engine-archive' else None
    except (OSError, ValueError):
        return None


def finish(text, packet, *, root, emit=None, context_root=None):
    try:
        return _finish(text, packet, root=root, emit=emit, context_root=context_root)
    except OSError as exc:  # the answer is there; only a choice card that cannot be saved is left out
        logging.getLogger(__name__).warning('A choice card could not be saved: %s', exc)
        return {'options': None, 'optionsGate': packet}


def _finish(text, packet, *, root, emit=None, context_root=None):
    started = time.perf_counter()
    parsed = extract(text) or extract_disposition(text)
    if parsed and parsed['id'] != packet['id']:
        try:
            source = _path(root, parsed['id'])
            if not source.is_file() and context_root:
                source = _path(context_root, parsed['id'])
            planned = json.loads(source.read_text(encoding='utf-8'))
            if planned.get('proposal'):
                packet = planned
        except (OSError, ValueError, KeyError):
            pass
    if not packet.get('proposal'):
        return {'options': None, 'optionsGate': packet}
    value = extract(text, packet['id'])
    archive_engine = None
    adviser = _path(root, packet['id']).with_suffix('.adviser.json')
    try:
        proposal = json.loads(adviser.read_text(encoding='utf-8'))
        if value and proposal.get('source') == 'options-engine-archive' and proposal.get('status') == 'returned':
            value = validate({**proposal['packet'], 'id': packet['id']}, packet['id'])
            run = proposal['engine']
            archive_engine = {'engine': run['problem']['domain'], 'source': 'options-engine-archive',
                'runId': run['id'], 'dataLevel': run['dataLevel']['level'],
                'results': [{'id': item['id'], 'engineOptionId': item['engineOptionId'],
                    'highlights': next(row['judge']['evidence'][:3] for row in run['options'] if row['id'] == item['engineOptionId'])}
                    for item in proposal['packet']['alternatives']]}
    except (OSError, ValueError, KeyError, StopIteration):
        pass
    # Old receipts remain readable; a winning original never needs a choice card.
    status = 'offered' if value else 'missing_or_invalid'
    disposition = extract_disposition(text, packet['id'])
    if disposition:
        status = 'reuse_selected' if disposition['disposition'] == 'reuse' else 'original_retained'
    elif value and value['recommendation'] == 'original':
        value, status = None, 'original_retained'
    elif not value and packet.get('contractVersion', 1) == 2 and '```neyvia-options' not in (text or ''):
        status = 'not_offered'
    path = _path(root, packet['id'])
    persisted = threading.Event()
    engine = archive_engine or (_enrich(value, packet, root, persisted=persisted) if value else None)
    from .harness_jobs import _exclusive_job_lock
    try:
        with _exclusive_job_lock(path):
            if path.is_file():
                saved = json.loads(path.read_text(encoding='utf-8'))
                if saved.get('choice'):
                    return {'options': saved.get('options'), 'optionsGate': {k: v for k, v in saved.items() if k != 'options'}}
            result = {**packet, 'options': value, 'status': status}
            if engine is not None:
                result['engine'] = engine
            result['briefRoot'] = str(context_root or packet.get('briefRoot') or root)
            adviser = path.with_suffix('.adviser.json')
            if adviser.is_file():
                result['proposer'] = json.loads(adviser.read_text(encoding='utf-8'))
            if value:
                _update_brief(result)
            atomic_write_json(path, result)
    finally:
        persisted.set()
    _events(root, {'event': result['status'], 'id': packet['id'], 'sessionId': packet['sessionId']})
    if value and packet.get('sessionId'):
        from .neyvia_notify import request_attention, route
        from .connected_sessions.neyvia import NeyviaAdapter
        session = packet['sessionId']
        if not session.startswith('external:'):
            session = NeyviaAdapter._sid(session.removeprefix('neyvia:'))
        request_attention(context_root or root, session,
                          {'requestId': 'options:' + packet['id'], 'title': value['goal']},
                          title='Choose an approach',
                          href=route('run', chatSessionId=session, optionsId=packet['id'], requestId='options:' + packet['id']))
    if value and emit:
        emit({'kind': 'runtime.options', 'message': '', 'data': {'options': value, 'engine': engine}})
    result['finishMs'] = round((time.perf_counter() - started) * 1000, 2)
    return {'options': value, 'optionsGate': {k: v for k, v in result.items() if k != 'options'}}


_PROPOSER_SLOT = threading.BoundedSemaphore(1)
_ENGINE_SLOTS = threading.BoundedSemaphore(2)
_WARM_LOCK = threading.Lock()
_WARM_AT = 0.


def _warm_judge(request, root):
    """Proposal-only precomputation, bounded by the same two worker slots."""
    global _WARM_AT
    with _WARM_LOCK:
        if time.monotonic() - _WARM_AT < 10 or not _ENGINE_SLOTS.acquire(blocking=False):
            return
        _WARM_AT = time.monotonic()
    def run():
        try:
            from .options_engine.judges.architecture import judge
            judge({'text': request, 'artifact': {}}, {'root': str(root)})
        except Exception:
            pass
        finally:
            _ENGINE_SLOTS.release()
    threading.Thread(target=run, daemon=True, name='options-judge-warm').start()


def _save_late_engine(root, identity, value, engine):
    from .harness_jobs import _exclusive_job_lock
    path = _path(root, identity)
    with _exclusive_job_lock(path):
        saved = json.loads(path.read_text(encoding='utf-8'))
        if saved.get('choice') or saved.get('options') != value:
            return
        saved['engine'] = engine
        atomic_write_json(path, saved)


def _enrich(value, packet, root, timeout=1.35, *, persisted=None):
    """Advisory host measurements beside the signed/display-compared card value.

    A daemon and a fixed slot cap prevent slow sibling imports from accumulating
    threads. After timeout, the same worker updates only engine under the choice
    lock, after finish has saved the packet. A choice always wins that race.
    """
    fallback = {'engine': 'judge timeout', 'dataLevel': 'Judge unavailable in time — shown without repo measurements'}
    if not _ENGINE_SLOTS.acquire(blocking=False):
        return {**fallback, 'engine': 'judge busy'}
    result, done, decided, late = [], threading.Event(), threading.Event(), threading.Event()
    def run():
        try:
            text = ' '.join([value['idea'], value['goal'], packet.get('intentKind', '')]).lower()
            domain = ('math' if re.search(r'\b(math|equation|theorem|proof)\b', text) else
                      'design' if re.search(r'\b(visual|layout|typography|palette|animation)\b', text) else
                      'code' if re.search(r'\b(algorithm|refactor|function|parser)\b', text) else 'architecture')
            from .options_engine.judges import get
            judge_fn = get(domain)
            if judge_fn is None:
                result.append({'engine': domain + ' judge missing', 'dataLevel': 'Repo judge not available yet'})
                return
            candidates = [{'id': key, 'domain': domain, 'lens': key,
                           'text': ' '.join([option['title'], option['gain'], option['cost']]),
                           'artifact': {}}
                          for key, option in [('original', value['original']), *[(a['id'], a) for a in value['alternatives']]]]
            context = {'root': str(root), 'repo': str(Path(__file__).resolve().parents[2]),
                       'session_id': packet.get('sessionId', ''),
                       'files': re.findall(r'(?:src|web|manuals)/[\w./-]+', value['idea'])}
            if domain == 'architecture':
                from .options_engine.judges.architecture import judge_many
                measured = judge_many(candidates, context)
            else:
                rows = [{'id': o['id'], **judge_fn(o, context)} for o in candidates]
                measured = {'engine': domain, 'results': rows,
                            'dataLevel': next((r['dataLevel'] for r in rows if r.get('dataLevel')), 'repo map only')}
            result.append(measured)
        except Exception as exc:
            result.append({'engine': 'core missing' if isinstance(exc, ImportError) else 'judge unavailable',
                           'dataLevel': 'Repo judge unavailable — shown without measurements', 'reason': str(exc)[:240]})
        finally:
            done.set()
            decided.wait()
            try:
                if late.is_set() and persisted is not None:
                    persisted.wait()
                    if result:
                        _save_late_engine(root, packet['id'], value, result[0])
            except (OSError, ValueError):
                pass  # Saved card remains valid even if advisory persistence fails.
            finally:
                _ENGINE_SLOTS.release()
    threading.Thread(target=run, daemon=True, name='options-judge').start()
    ready = done.wait(timeout)
    if not ready:
        late.set()
    decided.set()
    return result[0] if ready and result else fallback


def _update_brief(packet):
    value = packet['options']
    from .intent_brief import build, load
    session = packet.get('briefId') or packet['sessionId'] or packet['id']
    brief = load(session, root=packet['briefRoot']) or build(packet.get('idea') or value['idea'], session, root=packet['briefRoot'])
    packet['intentBriefId'] = brief['id']


def choose(root, identity, choice, *, operator, state_root=None):
    if not operator:
        raise PermissionError('An authenticated operator must choose')
    if choice not in {'original', 'practical', 'inventive', 'combine', 'dismiss'}:
        raise ValueError('Unknown option choice')
    path = _path(root, identity)
    from .harness_jobs import _exclusive_job_lock
    with _exclusive_job_lock(path):
        packet = json.loads(path.read_text(encoding='utf-8'))
        value = validate(packet.get('options'), identity)
        if packet.get('choice'):
            if packet['choice'] != choice:
                raise ValueError('Choice already recorded; state a correction in chat')
            return {'id': identity, 'choice': choice, 'saved': True}
        selected = value['original'] if choice == 'original' else next((a for a in value['alternatives'] if a['id'] == choice), None)
        decision = {'kind': 'options-choice', 'optionsId': identity, 'idea': value['idea'], 'goal': value['goal'],
                    'choice': choice, 'selected': selected, 'operator': operator, 'authorityGranted': False}
        if choice == 'combine':
            recommended = next((a for a in value['alternatives'] if a['id'] == value['recommendation']), value['alternatives'][0])
            decision['selected'] = {'original': value['original'], 'alternative': recommended}
        selected_title = selected['title'] if selected else (
            'Combine ' + value['original']['title'] + ' with ' + recommended['title'] if choice == 'combine' else choice)
        now = datetime.now(timezone.utc).isoformat()
        task_memory.record_episode(root, source='note', source_ref='options:' + identity, request=value['idea'],
                                   title='Option choice: ' + value['idea'][:90] + ' / ' + selected_title[:90],
                                   summary='Explicit operator choice: ' + selected_title + '. Goal: ' + value['goal'],
                                   decisions=[decision], outcome='unknown', finished_at=now, started_at=now,
                                   intent_kind=packet.get('intentKind', ''), **_places(state_root or root, packet))
        from .learning_results import decide, observe
        result_id = advisory(decide, root, default='options:' + identity, loop='options', question=value['idea'],
            options=[value['original'], *value['alternatives']], chosen=decision['selected'] or choice,
            source={'optionsId': identity, 'sessionId': packet.get('sessionId') or ''}, decision_id='options:' + identity)
        advisory(observe, root, result_id, 'ignored' if choice == 'dismiss' else 'user-kept', {'choice': choice, 'operator': operator})
        packet['learningResultId'] = result_id
        packet['optionsEngineHook'] = {'status': 'pending', 'reason': 'Learning follows durable acceptance.'}
        from .intent_brief import load as load_brief, update as update_brief
        brief_session = packet.get('briefId') or packet['sessionId'] or identity
        current = load_brief(brief_session, root=packet.get('briefRoot') or root)
        if selected and current and current['id'] == packet.get('intentBriefId'):
            update_brief(brief_session, direction=selected, root=packet.get('briefRoot') or root)
        packet['choice'] = choice
        packet['receiptRoot'] = str(state_root or root)
        atomic_write_json(path, packet)
    from .neyvia_notify import notifier
    notifier(state_root or root).resolve(request_id='options:' + identity)
    _events(root, {'event': 'dismissed' if choice == 'dismiss' else 'accepted', 'id': identity, 'choice': choice})
    # The accepted event and task-memory decision exist before the optional core
    # bridge reads them. Slow storage cannot hold the operator's button response.
    def learn():
        try:
            from .options_engine.outcomes import record_pick
            engine = packet.get('engine') or {}
            judged = next((r for r in engine.get('results', []) if r.get('id') == choice), {})
            receipt = record_pick(root, identity, choice, session_id=packet.get('sessionId', ''),
                selected=decision['selected'], files=judged.get('files'),
                judged={**judged, 'dataLevel': engine.get('dataLevel', 'repo map only'),
                        'receiptRoot': str(state_root or root)})
            with _exclusive_job_lock(path):
                saved = json.loads(path.read_text(encoding='utf-8'))
                if saved.get('choice') == choice:
                    saved['optionsEngineHook'] = receipt
                    atomic_write_json(path, saved)
        except Exception:
            pass  # Durable options-choice episode remains available for retry.
    threading.Thread(target=learn, daemon=True, name='options-pick-ledger').start()
    return {'id': identity, 'choice': choice, 'saved': True}


def _spoken_choice(request, root, session_id):
    """Only explicit short user answers to this chat's most recent offered card."""
    match = re.fullmatch(r'\s*(keep (?:mine|my idea)|use (?:this|the practical option|the inventive option)|combine(?: them)?|dismiss(?: this)?)\s*[.!]?\s*', request, re.I)
    if not match or not session_id:
        return None
    from .project_privacy import read_plain
    folder = Path(root) / '.agent_control' / 'options'
    paths = sorted(folder.glob('*.json'), key=lambda p: p.lstat().st_mtime, reverse=True)[:40]
    for path in paths:
        try:
            packet = json.loads(read_plain(path))
        except (OSError, ValueError):
            continue  # a link or a pipe that a project brought, or a broken card: the others still count
        if not isinstance(packet, dict) or packet.get('sessionId') != session_id or not packet.get('options'):
            continue
        answer = match[1].lower()
        choice = ('original' if answer.startswith('keep') else 'combine' if answer.startswith('combine')
                  else 'dismiss' if answer.startswith('dismiss') else 'inventive' if 'inventive' in answer
                  else 'practical' if 'practical' in answer else packet['options']['recommendation'])
        saved = choose(root, packet['id'], choice, operator='explicit-user-turn')
        return {**saved, 'selected': packet['options']['original'] if choice == 'original' else
                next((a for a in packet['options']['alternatives'] if a['id'] == choice), None)}
    return None


def proposer_config():
    from .efficient_workflow import DEFAULT_ROUTES
    route = DEFAULT_ROUTES['planner']
    return {**route, 'runtimeId': os.environ.get('NEYVIA_OPTIONS_RUNTIME', route['runtimeId']),
            'provider': os.environ.get('NEYVIA_OPTIONS_PROVIDER', route['provider']),
            'model': os.environ.get('NEYVIA_OPTIONS_MODEL', route['model']),
            'effort': os.environ.get('NEYVIA_OPTIONS_EFFORT', 'medium'),
            'timeout': max(1, min(120, int(os.environ.get('NEYVIA_OPTIONS_TIMEOUT', '35')))),
            'outputBudget': max(128, min(1200, int(os.environ.get('NEYVIA_OPTIONS_OUTPUT_BUDGET', '700')))),
            'outputBudgetEnforcement': 'prompt limit; deadline enforced',
            'transport': 'codex-exec', 'role': 'planner'}


def planner_held(root, chat=None):
    """Why the independent planner, which is OpenAI's model, may not read this chat's idea; "" when it may."""
    from .chat_sharing import held_back_for
    return held_back_for(root, 'openai', chat)


def propose(idea, goal, *, root):
    """Bounded independent planner; returns divergence, never a decision or fallback."""
    from .options_engine.core import for_better_options
    return for_better_options(idea, goal, root=root)


def _save_proposer(root, packet, path, *, release_slot=False):
    try:
        result = propose(packet['idea'], packet['idea'], root=root)
    except Exception as error:
        result = {'status': 'failed', 'error': type(error).__name__, 'route': proposer_config()}
    try:
        atomic_write_json(path, result)
        # A completed answer can precede the independent planner. Refresh only
        # an offered, unchosen card; finish rechecks choices under its lock.
        try:
            saved = json.loads(_path(root, packet['id']).read_text(encoding='utf-8'))
            if result.get('status') == 'returned' and saved.get('status') == 'offered' and saved.get('options') and not saved.get('choice'):
                finish('```neyvia-options\n' + json.dumps(saved['options']) + '\n```', saved, root=root)
        except (OSError, ValueError, KeyError):
            pass
    finally:
        if release_slot:
            _PROPOSER_SLOT.release()


def metrics(root):
    """Actual detected/offered/chosen counts; empty denominators remain unknown."""
    rows = read_jsonl(Path(root) / '.agent_control' / 'options' / 'events.jsonl')
    proposals = {r['id'] for r in rows if r['event'] == 'detected' and r.get('proposal')}
    offered = {r['id'] for r in rows if r['event'] == 'offered'}
    choices = {r['id'] for r in rows if r['event'] == 'accepted'}
    alternatives = {r['id'] for r in rows if r['event'] == 'accepted' and r.get('choice') in {'practical', 'inventive'}}
    return {'proposalTurns': len(proposals), 'offered': len(offered), 'choices': len(choices),
            'coverage': len(offered) / len(proposals) if proposals else None,
            'choiceRate': len(choices) / len(offered) if offered else None,
            'acceptRate': len(alternatives) / len(offered) if offered else None}
