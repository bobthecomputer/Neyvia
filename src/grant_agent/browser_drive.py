"""Browser adapter for the shared LAYA loop and observed agent actions."""
from __future__ import annotations

from contextvars import ContextVar
import copy
import re
import time
from urllib.parse import urlsplit

from .laya_drive import Driver, _json, plain_line
from .browser_retention import PRIVATE
from .browser_site_manuals import fresh_observation, resolve_target, target_for

ACTIVE = ContextVar('browser_drive_action', default=None)
WATCHING = ContextVar('browser_drive_watch', default=None)
TYPING = {'fill', 'select', 'key', 'type'}
# What the code sent for one sign-in is called; the names of passwords, cards and pins are neyvia_cua.SECRET.
_CODE = re.compile(r'\botp\b|one[ -]?time|(?:verification|confirmation|authentication|authenticator|login|sign-in|access|sms|e-?mail|digit) code|'
                   r'^\W*(?:enter |type )?(?:the |your )?code\W*$|code (?:sms|re\u00e7u|d.acc\u00e8s|d.authentification|de (?:v\u00e9rification|confirmation|s\u00e9curit\u00e9))|'
                   r'num\u00e9ro de (?:la )?carte|carte (?:bancaire|de cr\u00e9dit)|cryptogramme', re.I)
IDLE_S = 900  # a goal nobody worked on for this long is no longer what the next click is for


class TabDriver(Driver):
    """A goal in one tab, for the chat that gave it. `private`: nothing from the tab is looked up, learned or recorded."""
    private = False

    def _row(self, state, action, **fields):
        """The ledger keeps which control was used and how it went, not what was typed there or what the page then said;
        the open tab's own list of steps still shows it."""
        kept = {key: value for key, value in action.items() if key not in {'value', 'expect'}} if isinstance(action, dict) else action
        row = super()._row(state, kept, **fields)
        row['action'] = action
        return row


def _secret(element, action):
    """A field whose content is never learned: one the page marks as secret, or one that is named like one."""
    from .neyvia_cua import SECRET
    name = str(element.get('name') or '')
    return bool(element.get('secret') or action in TYPING and (SECRET.search(name) or _CODE.search(name)))


def _acting_chat():
    """The chat whose agent makes this call; '' for the owner or an unknown caller (its steps then count for no chat)."""
    from .browser_site_policy import current_chat
    return current_chat()


def begin(service, args, *, chat=None):
    """Give the tab a goal. It belongs to the acting chat, or to `chat` when the person resumes that chat's task."""
    tab = service.tab(args)
    scope = urlsplit(tab['url'])
    driver = TabDriver(service.root, 'browser', args['goal'], inputs=args.get('inputs'),
                       scope=scope.scheme + '://' + scope.netloc, chat=_acting_chat() if chat is None else chat)
    driver.private = bool(tab.get('private'))
    driver.browser_context = args.get('layaContext')
    # What was asked for counts like the goal: "Approve it" and "Decline it" can come with the same goal on the same page.
    driver.asked = {key: args[key] for key in ('requirements', 'checks') if args.get(key)}
    driver.used = time.monotonic()
    if not hasattr(service, 'drive_tasks'):
        service.drive_tasks = {}
        service.drive_pending = {}
    service.drive_tasks[tab['id'], driver.chat] = driver
    publish(service, tab['id'], driver)
    return driver


def _unfinished(service, tab_id, chat):
    """The goal this chat is still working on in this tab. Another chat's goal is never an answer here."""
    driver = getattr(service, 'drive_tasks', {}).get((tab_id, chat))
    if driver is None or getattr(driver, 'browser_completed', False) or time.monotonic() - driver.used > IDLE_S:
        return None
    driver.used = time.monotonic()
    return driver


def leave(service, tab_id):
    """The tab goes to another address or closes: what is clicked there later answers none of the goals it had. Only the
    goal whose own step goes there stays."""
    own = (ACTIVE.get() or {}).get('driver')
    for key, driver in list(getattr(service, 'drive_tasks', {}).items()):
        if key[0] == tab_id and driver is not own:
            service.drive_tasks.pop(key, None)


def publish(service, tab_id, driver):
    summary = driver.summary()
    with service.lock:
        service.tab({'tabId': tab_id})['drive'] = summary
        service.save()
    from .neyvia_agentview import _VIEWS
    view = _VIEWS.get(str(service.root))
    if view:
        with view.lock:
            runs = [run for run in view.runs.values() if any(surface.source == 'browser' and surface.ref == tab_id for surface in run.surfaces.values())]
            if runs:
                run = max(runs, key=lambda item: item.last_t)
                run.drive, run.dirty = summary, True
                view.save(run)


def _seen(element):
    return {'target': target_for(element), 'actions': sorted(element.get('actions') or ()), 'enabled': element.get('enabled', True),
            **{key: element[key] for key in ('type', 'value', 'href', 'checked', 'selected', 'expanded', 'form', 'options', 'dates')
               if element.get(key) is not None}}


def state(driver, observation):
    """Everything that tells this page from another one, never DOM refs or layout: two invoices can share the path and
    every button, and differ only in the address, the title, the text, a field that cannot be edited or where a form goes.
    This stays in memory; the driver keeps a digest of it. `truncated`: something was cut off, so two pages can look alike."""
    cut = any(e.get(key) for e in observation.get('elements', []) for key in ('nameTruncated', 'valueTruncated', 'hrefTruncated'))
    cut = cut or any(frame.get('status') != 'observed' for frame in observation.get('frames', []))  # a frame that could not be read
    elements = sorted((_seen(e) for e in observation.get('elements', []) if not e.get('secret')), key=_json)
    return {'asked': driver.asked, 'page': urlsplit(observation.get('url', '')).path,
            'identity': {key: observation.get(key) for key in ('url', 'title', 'text')},
            'controls': [e for e in elements if e['actions']], 'fixed': [e for e in elements if not e['actions']],
            'frames': [frame.get('url') for frame in observation.get('frames', [])],
            'authentication': observation.get('authentication', {}), 'readyState': observation.get('readyState'),
            'truncated': bool(observation.get('truncated') or cut)}


def _transformer(service, tab_id, driver, observation, owner):
    """Existing calibrated browser attachment; uncalibrated goal scopes abstain."""
    from .laya_service import browser_decide
    from .laya_drive import autonomous
    options = []
    for element in observation.get('elements', []):
        for verb in element.get('actions', []):
            values = list(driver.inputs.values()) if verb in {'fill', 'select'} else [None]
            if verb not in {'click', 'fill', 'select', 'scroll'} or element.get('secret') or not element.get('enabled', True):
                continue
            for value in values:
                action = {'action': verb, 'target': target_for(element)}
                if not autonomous(action):
                    continue
                options.append({'id': str(len(options)), 'description': f"{verb} {element.get('name', '')}" + (f" = {value}" if value is not None else ''),
                                'args': {'element': element['id'], 'action': verb, **({'value': str(value)} if value is not None else {})}})
    context = driver.browser_context or {'goal': driver.goal, 'options': options[:11] + [{'id': 'escalate', 'description': 'Ask the agent; no action is grounded'}]}
    if len(context.get('options', [])) < 2:
        return {'route': 'escalate', 'reason': 'no-grounded-candidates'}
    # A context the agent wrote is text its model produced, not text it was spared.
    result = browser_decide(service, {'tabId': tab_id, 'question': 'grounded_action', 'context': context,
                                      **({'claims': False} if driver.browser_context else {})}, owner=owner)
    selected = result.get('selected_action')
    if not selected:
        return {'route': 'escalate', 'reason': result.get('browser_policy', {}).get('reason', result.get('status')), 'source': 'laya-browser-head'}
    element = next(e for e in observation['elements'] if e['id'] == selected['element'])
    # None: this browser has no calibration, so the answer is not sure enough to act on.
    return {'route': 'laya', 'source': 'laya-browser-head', 'confidence': result['browser_policy'].get('decision_confidence') or 0,
            'action': {'target': target_for(element), **{k: selected[k] for k in ('action', 'value', 'expect') if k in selected}}}


def step(service, tab_id, driver, observation, *, owner=False):
    from .browser_task import _wall
    if driver.private:
        return {'ok': False, 'route': 'escalate', 'reason': PRIVATE}
    driver.used = time.monotonic()
    semantic = state(driver, observation)
    decision = driver.ask(semantic, fallback=lambda: _transformer(service, tab_id, driver, observation, owner))
    if decision['route'] != 'laya':
        return {**driver.escalate(decision['reason'], state=semantic, latency_ms=decision['latencyMs']), 'decision': decision}
    fresh = None

    def allowed(action):
        nonlocal fresh
        fresh = fresh_observation(service, tab_id, owner)
        if not service.tab({'tabId': tab_id})['agentGranted'] or _wall(fresh) or state(driver, fresh) != semantic or semantic['truncated']:
            return False
        resolve_target(fresh, action['target'], action['action'])
        return True

    def dispatch(action):
        token = ACTIVE.set({'decidedBy': 'laya', 'driver': driver})
        try:
            from .browser_site_manuals import action_batch
            return action_batch(service, {'tabId': tab_id, 'revision': fresh['revision'], 'steps': [action]},
                         owner=False, initial_observation=fresh)
        finally:
            ACTIVE.reset(token)

    result = driver.execute(semantic, decision, allowed=allowed, dispatch=dispatch,
                            postcheck=lambda action, effect: effect.get('verification', {}).get('verified') is True)
    publish(service, tab_id, driver)
    return {**result, 'decision': decision}


def watch_request(service, args, owner, call):
    """Wrap the actual action seam; queued native effects learn upon completion."""
    from .neyvia_agentview import AGENT_CLIENT
    if ACTIVE.get() or owner and not AGENT_CLIENT.get():
        return call()
    before = copy.deepcopy(service.projections.get(args.get('tabId'), {}))
    target = next((e for e in before.get('elements', []) if str(e['id']) == str(args.get('element'))), None)
    if not target or _secret(target, args.get('action')) or service.tab(args).get('private'):
        return call()
    chat = _acting_chat()
    # A chat without a goal of its own in this tab still has its steps recorded, as nobody's answer to a goal.
    driver = _unfinished(service, args['tabId'], chat) or begin(service, {'tabId': args['tabId'], 'goal': 'Agent browser actions'}, chat=chat)
    action = {'target': target_for(target), **{k: args[k] for k in ('action', 'value', 'expect') if k in args}}
    if action.get('action') == 'drag':
        destination = next((e for e in before.get('elements', []) if str(e['id']) == str(args.get('destination')) and not e.get('secret')), None)
        if not destination:
            return call()
        action['destination'] = target_for(destination)
    # A queued native action finishes later on another thread, so the chat is taken here.
    pending = {'driver': driver, 'tabId': args['tabId'], 'state': state(driver, before), 'action': action, 'chat': chat,
               'beforeText': before.get('text', ''), 'began': time.perf_counter()}
    try:
        watching = WATCHING.set(pending)
        try:
            result = call()
        finally:
            WATCHING.reset(watching)
    except Exception as error:
        if getattr(error, 'receipt', None):
            finish_watch(service, pending, error.receipt)
        raise
    if result.get('actionId') and result.get('status') == 'queued':  # a native action completes later; a headless one is already done
        if not pending.get('registered'):
            service.drive_pending[result['actionId']] = pending
    else:
        finish_watch(service, pending, result)
    return result


def finish_watch(service, pending, result):
    driver, action = pending['driver'], pending['action']
    verified = result.get('verification', {}).get('verified') is True
    # Learn a concrete transition after click, rather than just a generic DOM
    # change. The same independent expected text must survive the next replay.
    if verified and action['action'] == 'click' and not action.get('expect'):
        before = pending.get('beforeText', '')
        after = result.get('observation', {}).get('text', '')
        added = [line for line in after.splitlines() if line.strip() and line not in before.splitlines()]
        if added:
            # LAYA keeps no line that tells something of the page, such as an amount or a name: prefer plain words.
            shown = next((line for line in reversed(added) if plain_line(line)), added[-1])
            action = {**action, 'expect': {'path': '/text', 'contains': shown[:200]}}
    evidence = {'passed': verified, 'receipt': driver.task_id + ':agent:' + str(len(driver.rows)), 'verifier': 'browser-native-effect'}
    learned = driver.learn_by_watching(pending['state'], action, verified=verified,
        evidence=evidence,
        latency_ms=pending.get('latencyMs', (time.perf_counter() - pending['began']) * 1000),
        tokens=pending.get('tokens'), source=pending.get('source', 'agent'), chat=pending.get('chat'))
    publish(service, pending['tabId'], driver)
    return learned


def watch_model(service, tab_id, driver, before, choice, element, effect, receipt, action_ms):
    if driver.private:
        return {'learned': False, 'reason': 'private'}
    if _secret(element, choice['kind']):
        return {'learned': False, 'reason': 'secret'}
    action = {'target': target_for(element), 'action': choice['kind'], 'value': choice.get('value', '')}
    return finish_watch(service, {'driver': driver, 'tabId': tab_id,
        'beforeText': before.get('text', ''), 'state': state(driver, before), 'action': action,
        'began': time.perf_counter(), 'latencyMs': receipt.get('ms', 0) + action_ms,
        'tokens': receipt.get('usage'), 'source': receipt.get('model', 'agent')}, effect)


def finish_pending(service, action_id, result):
    pending = getattr(service, 'drive_pending', {}).pop(action_id, None)
    if pending:
        finish_watch(service, pending, result)
