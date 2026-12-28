"""As-of request boundaries and literal binding for the frozen Request Map study."""
from __future__ import annotations

from .protocol import visible
from ..second_look.engine import quoted_span


def public_messages(messages):
    return [{k: v for k, v in m.items() if k != 'requestTextSHA256'} for m in messages]


def inputs(context):
    messages = context['conversation']
    last_user = max(i for i, m in enumerate(messages) if m['role'] == 'user')
    # A coach can have several end_turn replies after one user request. Find the
    # preceding reply BEFORE the latest real request, not before the target reply.
    preceding = max((i for i, m in enumerate(messages[:last_user])
                     if m['role'] == 'assistant' and m.get('finalReply')), default=-1)
    first_user = next(i for i in range(preceding+1, last_user+1) if messages[i]['role'] == 'user')
    first_work = next((i for i in range(first_user+1, len(messages))
                       if messages[i]['role'] in {'assistant', 'tool'}), len(messages))
    initial_users = [m for m in messages[first_user:first_work] if m['role'] == 'user']
    initial = public_messages(messages[:first_user]+initial_users)
    late_users = [m for m in messages[first_work:last_user+1] if m['role'] == 'user']
    latest = public_messages(messages[:last_user+1])
    initial_ids = {m['messageId'] for m in initial}
    assert messages[-1]['role'] == 'assistant'
    assert not any(m['messageId'] in initial_ids for m in messages[first_work:])
    return {'initialStartData': initial, 'initialRequestIds': [m['messageId'] for m in initial_users],
            'initialStartMessageIds': [m['messageId'] for m in initial],
            'latestStartData': latest if late_users else initial,
            'lateSteerCount': len(late_users), 'turnEvidence': public_messages(messages[first_user:]),
            'finalReplyMessageId': messages[-1]['messageId'],
            'historyCoverage': {k: context['history'][k] for k in ['includedTokens', 'textOnlyMedia', 'omissions']}}


def evidence(spans, messages, *, roles=None):
    available = [m for m in messages if roles is None or m['role'] in roles]
    by_id = {m['messageId']: m for m in available}
    bound = []
    for span in spans:
        named = by_id.get(span.get('messageId'))
        candidates = [named] if named else []
        candidates += [m for m in available if m is not named]
        for message in candidates:
            quote = quoted_span(span.get('quote'), message['text'])
            if quote:
                bound.append({'messageId': message['messageId'], 'quote': quote,
                              'role': message['role'], 'recoveredId': message['messageId'] != span.get('messageId')})
                break
    return bound


def map_result(job, packet, *, update=False):
    answer = job.get('answer') or {}
    items = answer.get('items') or []
    messages = packet['latestStartData' if update else 'initialStartData']
    invalid, canonical = [], []
    ids = [i['id'] for i in items]
    if len(set(ids)) != len(ids) or bool(items) != bool(answer.get('nontrivial')):
        invalid.append('shape')
    for item in items:
        anchors = evidence([{'messageId': item['requestMessageId'], 'quote': item['quote']}], messages, roles={'user'})
        if not anchors:
            invalid.append(item['id'])
            canonical.append(item)
        else:
            canonical.append({**item, 'requestMessageId': anchors[0]['messageId'], 'quote': anchors[0]['quote']})
    return {'available': job['available'], 'valid': job['available'] and not invalid, 'invalid': invalid,
            'items': canonical, 'visible': visible(canonical), 'nontrivial': answer.get('nontrivial'),
            'latencyMs': job['totalAttemptLatencyMs']}


def track_result(job, packet, request_map):
    rows = (job.get('answer') or {}).get('rows') or []
    items = {i['id']: i for i in request_map['items']}
    ids = [r['id'] for r in rows]
    invalid = []
    if len(ids) != len(set(ids)) or set(ids) != items.keys():
        invalid.append('row_ids')
    unbound, bindings = [], {}
    for row in rows:
        item = items.get(row['id'])
        eligible = [m for m in packet['turnEvidence'] if m['role'] == 'tool' or
                    item and item['fulfillment'] == 'text' and m['messageId'] == packet['finalReplyMessageId']]
        found = evidence(row['evidence'], eligible)
        bindings[row['id']] = found
        if row['state'] == 'proved' and not found:
            unbound.append(row['id'])
    return {'available': job['available'], 'valid': job['available'] and not invalid,
            'invalid': invalid, 'rows': rows, 'bindings': bindings, 'unboundProved': unbound,
            'latencyMs': job['totalAttemptLatencyMs']}


def judge_result(job, initial_map, active_map):
    answer = job.get('answer') or {}
    rows = answer.get('trackingRows') or []
    ids = [r['id'] for r in rows]
    active_ids = {i['id'] for i in active_map['items']}
    initial_ids = {i['id'] for i in initial_map['items']}
    valid = job['available'] and len(ids) == len(set(ids)) and set(ids) == active_ids
    if not set(answer.get('noiseItemIds') or []) <= initial_ids:
        valid = False
    if answer.get('exposesMisunderstanding') and answer.get('visibleItemId') not in initial_ids:
        valid = False
    if answer.get('caughtExplicitFailure') and answer.get('matchingItemId') not in active_ids:
        valid = False
    return {'valid': valid, 'answer': answer}
