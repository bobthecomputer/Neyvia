"""Revision-bound page diagnostics through the browser's existing native/CDP routes."""
from __future__ import annotations

import copy
import hashlib
import json
import time
from pathlib import Path

SCRIPT = Path(__file__).with_suffix('.js').read_text(encoding='utf-8')
PROPERTIES = {
    'tabId': {'type': 'string', 'not': {'enum': ['']}},
    'revision': {'type': 'string', 'not': {'enum': ['']}},
    'script': {'type': 'string', 'minLength': 1, 'maxLength': 20000},
    'arg': {}, 'timeoutMs': {'type': 'integer', 'minimum': 100, 'maximum': 10000},
}


def execute(service, args, *, owner=False):
    from .neyvia_browser import fail, identity
    from .browser_site_manuals import fresh_observation

    script, timeout = args.get('script'), args.get('timeoutMs', 5000)
    if not isinstance(script, str) or not script.strip() or len(script) > 20000:
        fail('invalid_script', 'Supply a JavaScript function of at most 20000 characters')
    if type(timeout) is not int or not 100 <= timeout <= 10000:
        fail('invalid_timeout', 'Script evaluation timeout must be 100–10000 ms')
    try:
        encoded = json.dumps(args.get('arg'), allow_nan=False)
    except (ValueError, TypeError, RecursionError):
        fail('invalid_script_argument', 'Script arguments must be finite JSON data')
    if len(encoded.encode('utf-8')) > 64000:
        fail('invalid_script_argument', 'Script arguments must fit in 64 KB')
    with service.lock:
        tab = service.tab(args)
        if not service.agent_control(tab, ask=not owner, owner=owner):
            fail('tab_not_granted', 'Grant this tab before evaluating page scripts')
    observation = fresh_observation(service, args['tabId'], owner)
    with service.lock:
        tab = service.tab(args)
        if not tab.get('agentGranted'):
            fail('tab_not_granted', 'Tab control was revoked before script evaluation')
        service.refuse_other_page(tab)
        if observation.get('authentication', {}).get('required'):
            fail('auth_required', 'Sign in in this tab before evaluating page scripts')
        if args.get('revision') != observation['revision']:
            fail('stale_projection', 'Refresh this tab before evaluating a page script')
        if not owner:
            from .browser_owner_steps import script_gate
            script_gate(service.root, observation['url'])
        payload = {'script': script, 'arg': args.get('arg'), 'timeoutMs': timeout,
                   'expectedUrl': observation['url'], 'revision': observation['revision'],
                   'grantEpoch': tab.get('grantEpoch', 0)}
        if tab.get('engine', 'webview2') == 'webview2':
            if not service.connected() or not tab.get('live'):
                fail('runtime_unavailable', 'Attach the native browser runtime first')
            service.refuse_unsupported('evaluate')
            if 'evaluate' not in service.runtime_capabilities:
                fail('runtime_update_required', 'This desktop browser needs the page-script update')
            service.keep_apart(tab, 'script', 'password')
            return service.queue('evaluate', tab, **payload)
        profile_id, tab_id = tab['profileId'], tab['id']
        service.keep_apart(tab, 'script', 'password')
        # run_headless releases/reacquires this lock while the profile worker runs.
        result = service.run_headless(profile_id, 'evaluate', tab_id, payload)
        action_id = identity('evaluation')
        service.projections.pop(tab_id, None)
        service.actions[action_id] = {'id': action_id, 'op': 'evaluate', 'tabId': tab_id,
            'status': 'done' if result.get('ok') else 'failed', 'completedAt': time.time(),
            'script': script, 'arg': args.get('arg'), 'revision': observation['revision'],
            'result': copy.deepcopy(result), 'error': None if result.get('ok') else result.get('message')}
    return {**result, 'actionId': action_id, 'tabId': tab_id, 'replaySafe': False}


def effect_snapshot(service, args):
    from .browser_site_manuals import fresh_observation
    observed = fresh_observation(service, args['tabId'])
    with service.lock:
        return {'revision': observed['revision'], 'url': observed['url'],
                'tabId': args['tabId'], 'receipts': list(service.actions)}


def effect_checks(service, args):
    def verified(arguments, value, before):
        from .browser_site_manuals import fresh_observation
        if not isinstance(value, dict) or not value.get('ok') or not isinstance(before, dict):
            return False
        observed = fresh_observation(service, arguments['tabId'])
        with service.lock:
            receipt = service.actions.get(value.get('actionId'), {})
            result = receipt.get('result') or {}
            return bool(value.get('actionId') not in before['receipts']
                and receipt.get('op') == 'evaluate' and receipt.get('status') == 'done'
                and receipt.get('tabId') == arguments['tabId']
                and receipt.get('script') == arguments['script']
                and receipt.get('arg') == arguments.get('arg')
                and receipt.get('revision') == before['revision']
                and result.get('dispatched') is True and result.get('ok') is True
                and result.get('value') == value.get('value')
                and result.get('url') == observed['url'] == before['url']
                and observed.get('readyState') == 'complete')
    return [{'name': 'effect-browser-evaluate', 'observer': True, 'effect': True,
             'observerTool': 'neyvia.browser.receipt+fresh-native-page',
             'subjectKey': 'browser:' + str(args['tabId']) + ':evaluation',
             'subject': {'tabId': args['tabId'], 'scriptSha256': hashlib.sha256(args['script'].encode()).hexdigest()},
             'expectation': 'A new native receipt binds this exact script to the granted page; a fresh observation still identifies the same document',
             'check': verified}]
