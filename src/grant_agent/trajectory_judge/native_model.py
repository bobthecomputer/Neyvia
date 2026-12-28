"""One tool-free API request using an existing Neyvia Native connection profile and cheap route."""
from __future__ import annotations

import json
import math
import os
import threading
import time

from .model import POLICY, SCHEMA, object_json, ModelFailure

_prices = {}
_prices_lock = threading.Lock()


def _price_bound(base, provider, model, input_bytes, allowance, deadline):
    """Refuse unpriced native routes before inference. OpenRouter's own current text prices bound this request."""
    import httpx
    from ..outgoing import httpx_options
    if provider != 'openrouter' or base != 'https://openrouter.ai/api/v1':
        raise ValueError('judge Native route has no verified price ceiling; use the default Claude budgeted route or a priced OpenRouter profile')
    with _prices_lock:
        cached = _prices.get(model)
    if not cached or time.monotonic() - cached[0] > 60:
        remaining = min(3.0, deadline - time.monotonic())
        if remaining < .5:
            raise TimeoutError('no time left to verify the judge request price')
        with httpx.Client(timeout=remaining, follow_redirects=False, **httpx_options(base)) as client:
            response = client.get(base + '/models')
        if response.status_code != 200:
            raise ValueError('judge price catalog unavailable; no unpriced inference was sent')
        row = next((row for row in response.json().get('data', []) if row.get('id') == model), None)
        pricing = row.get('pricing') if isinstance(row, dict) else None
        if not isinstance(pricing, dict):
            raise ValueError('judge model has no provider price record; no inference was sent')
        cached = (time.monotonic(), pricing)
        with _prices_lock:
            _prices[model] = cached
    pricing = cached[1]
    try:
        prompt = float(pricing['prompt'])
        completion = float(pricing['completion'])
        request = float(pricing.get('request') or 0)
        reasoning = float(pricing.get('internal_reasoning') or 0)
    except (KeyError, ValueError, TypeError):
        raise ValueError('judge model text price is unknown; no inference was sent') from None
    if any(not math.isfinite(value) or value < 0 for value in (prompt, completion, request, reasoning)):
        raise ValueError('judge model text price cannot be bounded; no inference was sent')
    # One UTF-8 byte per input token is conservative for text; add protocol room and a 2x price margin.
    upper = 2 * ((input_bytes + 1024) * prompt + 3000 * (completion + reasoning) + request)
    if upper > allowance:
        raise ValueError('judge request price ceiling exceeds its remaining per-call allowance; no inference was sent')
    return {'source': base + '/models', 'maxEstimatedCostUsd': upper, 'maxOutputTokens': 3000,
            'inputTokenUpperBound': input_bytes + 1024, 'pricesAgeSeconds': round(time.monotonic() - cached[0], 3)}


def call(root, requested, payload, *, deadline, budget_usd, provider_env=None):
    import httpx
    from ..outgoing import httpx_options
    from ..connected_sessions.neyvia_options import parse_route_id
    from ..harness_registry import harness_gateway_environment, harness_profile_allowed, resolve_harness_profile
    selected = parse_route_id(requested)
    if not selected or selected[0] != 'neyvia-agent':
        raise ValueError('judge Native cheap model must be an exact neyvia-agent|provider|model route')
    _, provider, model = selected
    profile = resolve_harness_profile(root, 'neyvia-agent')
    if not profile or profile.get('providerId') != provider or not harness_profile_allowed(root, profile):
        raise ValueError('judge Native route requires an existing matching Neyvia Native connection profile')
    source_env = {**os.environ, **(provider_env or {})}
    env = {**source_env, **harness_gateway_environment(root, 'neyvia-agent', profile.get('id') or '', source_env)}
    key = env.get(profile.get('credentialEnv') or 'OPENAI_API_KEY', '')
    if not key:
        raise ValueError('judge Native connection credential is unavailable')
    base = str(profile.get('baseUrl') or '').rstrip('/')
    mode = profile.get('compatibilityMode')
    if not base or mode not in {'anthropic-gateway', 'openai-compatible'}:
        raise ValueError('judge Native connection must use the existing Anthropic Messages or OpenAI compatible profile')
    system = POLICY + '\nReturn one JSON object matching this schema; do not call tools.\n' + json.dumps(SCHEMA)
    user = json.dumps(payload, ensure_ascii=False)
    price_bound = _price_bound(base, provider, model, len((system + user).encode('utf-8')), budget_usd, deadline)
    remaining = deadline - time.monotonic()
    if remaining < 1:
        raise TimeoutError('no time left for the judge Native model')
    if mode == 'anthropic-gateway':
        from ..program_anthropic import messages
        endpoint = base + ('/messages' if base.endswith('/v1') else '/v1/messages')
        body = {'model': model, 'max_tokens': 3000, 'system': system, 'messages': messages(user)}
        headers = {'x-api-key': key, 'anthropic-version': '2023-06-01'}
    else:
        endpoint = base + '/chat/completions'
        body = {'model': model, 'max_tokens': 3000,
                'messages': [{'role': 'system', 'content': system}, {'role': 'user', 'content': user}],
                'reasoning': {'enabled': False}}
        headers = {'Authorization': 'Bearer ' + key}
    # Exactly one request, no transport retry or provider fallback. No agent, session, skills, memory or tools exist here.
    with httpx.Client(timeout=remaining, follow_redirects=False, **httpx_options(endpoint)) as client:
        response = client.post(endpoint, json=body, headers=headers)
    if response.status_code != 200:
        raise ValueError('judge Native provider refused the request (HTTP ' + str(response.status_code) + '); no substitution')
    value = response.json()
    actual = value.get('model')
    usage = value.get('usage') or {}
    reported_cost = usage.get('cost') if isinstance(usage, dict) else None
    finish = value.get('stop_reason') if mode == 'anthropic-gateway' else (value.get('choices') or [{}])[0].get('finish_reason')
    receipt = {'model': actual, 'requestedModel': requested, 'provider': provider,
               'modelApp': 'neyvia', 'costUsd': float(reported_cost) if isinstance(reported_cost, (int, float)) else None,
               'costReservationUsd': budget_usd, 'priceBound': price_bound,
               'costSource': 'provider-reported usage cost' if isinstance(reported_cost, (int, float)) else 'provider did not report cost; full call allowance retained',
               'usage': usage, 'modelCalls': 1, 'toolsEnabled': False, 'finishReason': finish}
    if actual != model:
        raise ModelFailure('judge Native model identity mismatch: requested ' + model + ', answered ' + str(actual), receipt)
    if mode == 'anthropic-gateway':
        content = value.get('content') or []
        if any(row.get('type') in {'tool_use', 'server_tool_use'} for row in content):
            raise ModelFailure('judge provider returned an unexpected tool call', receipt)
        text = '\n'.join(row.get('text') or '' for row in content if row.get('type') == 'text')
    else:
        message = (value.get('choices') or [{}])[0].get('message') or {}
        if message.get('tool_calls') or message.get('function_call'):
            raise ModelFailure('judge provider returned an unexpected tool call', receipt)
        text = message.get('content') or ''
    try:
        return object_json(text), receipt
    except ValueError as exc:
        reason = 'judge response exhausted its output budget before a JSON verdict' if finish == 'length' else str(exc)
        raise ModelFailure(reason, receipt) from None
