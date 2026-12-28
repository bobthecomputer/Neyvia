"""A saved sign-in fill needs its bound runtime receipt and a fresh private read."""
from __future__ import annotations

SUPPORTED = {'neyvia.browser.vault.fill'}


def _service(protocol):
    from ..neyvia_browser import service_for
    return service_for(protocol.gateway.root)


def snapshot_for(protocol, name, args):
    from ..browser_vault import _read, _target
    from ..neyvia_browser import wait_observation
    if args.get('submit', False):
        raise ValueError('Fill without submitting; authentication requires a site-specific observed outcome')
    service = _service(protocol)
    observed = service.request('observe', {'tabId': args['tabId']})
    if observed.get('actionId'):
        observed = wait_observation(service, observed)
    with service.lock:
        tab, entry = _target(service, _read(service), args, owner=False)
        # The host also takes this snapshot AFTER dispatch. A successful fill
        # changes the form revision; only the dispatch's existing CAS check and
        # private page script compare the admitted pre-fill revision.
        if tab.get('engine') != 'obscura' and 'vault.verify' not in service.runtime_capabilities:
            service.refuse_unsupported('vault.verify')
            raise ValueError('Update the native browser before a verified sign-in fill')
        return {'entryRevision': entry['revision'], 'profileId': tab['profileId'],
                'origin': entry['origin'], 'grantEpoch': tab.get('grantEpoch', 0)}


def _check(protocol, args, value, before):
    from ..browser_vault import _read, _target, wait_action
    if not isinstance(before, dict) or not isinstance(value, dict) or value.get('ok') is False:
        return False
    service = _service(protocol)
    receipt = wait_action(service, value['actionId'])
    result = receipt.get('result') or {}
    if (receipt.get('status') != 'done' or receipt.get('tabId') != args['tabId']
            or receipt.get('entryId') != args['entryId'] or receipt.get('revision') != args['revision']
            or result.get('status') != 'sign_in_filled'
            or result.get('verification', {}).get('verified') is not True
            or result.get('verification', {}).get('check') != 'exact_origin_form_values'):
        return False
    with service.lock:
        tab, entry = _target(service, _read(service), args, owner=False)
        if (entry['revision'] != before['entryRevision'] or tab['profileId'] != before['profileId']
                or entry['origin'] != before['origin'] or tab.get('grantEpoch', 0) != before['grantEpoch']):
            return False
    # This does not write, emit input/change events or submit the form.
    observed = service.request('vault.verify', {'tabId': args['tabId'], 'entryId': args['entryId']})
    return observed.get('ok') is True and observed.get('verified') is True and observed.get('authenticated') is False


def checks_for(protocol, name, args):
    if name not in SUPPORTED or args.get('submit', False):
        return []
    subject = 'browser:' + str(args.get('tabId')) + ':vault:' + str(args.get('entryId'))
    def check(arguments, value, before):
        try:
            return _check(protocol, arguments, value, before)
        except (KeyError, TypeError, ValueError, RuntimeError, OSError):
            return False
    return [{'name': 'saved-sign-in-filled', 'observer': True, 'effect': True,
             'subjectKey': subject, 'bindSubject': lambda arguments, value, before: subject,
             'observerTool': 'neyvia.browser.receipt+neyvia.browser.vault.verify',
             'subject': {key: args[key] for key in ('tabId', 'entryId') if key in args},
             'expectation': 'Bound fill receipt and a fresh non-mutating exact-form verification agree; no authentication claim',
             'check': check}]
