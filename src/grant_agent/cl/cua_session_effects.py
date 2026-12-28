"""Observer-bound agent-desktop session effects: start, register a window, act, end.

Outside harness chats may use Neyvia's private agent desktop. Their
changing calls go through CL, which admits an effect only with a grounded observer. cua.task.run had one
(cua_task_effects); these four had none, so an outside chat could read the desktop but never open a session on it.
Each check re-reads the desktop service's own state (session table, driver log, input guard), never the call's reply.
"""
from __future__ import annotations

from copy import deepcopy

SUPPORTED = {'neyvia.cua.start_session', 'neyvia.cua.register_window', 'neyvia.cua.action', 'neyvia.cua.end_session'}


def _service(protocol):
    from ..neyvia_cua import service_for
    return service_for(protocol.gateway.root)


def _guard_ok(service):
    guard = getattr(service.native, 'guard', None)
    return bool(guard) and bool(guard.check().get('ok'))


def _last_seq(service):
    return max((int(row.get('seq') or 0) for row in list(service.log)[-200:]), default=0)


def snapshot_for(protocol, name, args):
    if name not in SUPPORTED:
        return None
    service = _service(protocol)
    with service.lock:
        snapshot = {'sessions': sorted(service.sessions), 'seq': _last_seq(service)}
    identity = args.get('sessionId')
    host = getattr(protocol, 'host', None)
    if name == 'neyvia.cua.action' and identity and host is not None and str(identity) not in service.sessions:
        # The session lives in the service that runs the tools (see _dispatched_session): its log is the baseline.
        try:
            from .host import unwrap
            logged = unwrap(host.dispatch('neyvia.cua.log', {'sessionId': str(identity)}, action_id=''))
            snapshot['dispatchedSeq'] = int((logged or {}).get('next_seq') or 0)
        except Exception:  # noqa: BLE001 - without a baseline the effect stays unproven
            pass
    return snapshot


def _session_of(service, args, value):
    # cua.action results (launch_app above all) name their session only in the preview metadata; without it a
    # confirmed launch was reported as a failed effect.
    preview = ((value or {}).get('_meta') or {}).get('neyvia/preview') or {}
    identity = (value or {}).get('session') or preview.get('session') or args.get('sessionId') or args.get('session')
    if isinstance(identity, dict):
        identity = identity.get('id')
    return service.sessions.get(str(identity)) if identity else None


def _dispatched_session(protocol, args, value):
    """The session as the service that ran the call reports it. The agent's CL host can live in another process (the
    agent CLI) whose own CuaService never saw the new session: start_session's effect check then failed while its
    authored check, read through cua.state, passed, and done() was refused for good (12 Dec, L5a take 4)."""
    preview = ((value or {}).get('_meta') or {}).get('neyvia/preview') or {}
    identity = (value or {}).get('session') or preview.get('session') or args.get('sessionId') or args.get('session')
    if isinstance(identity, dict):
        identity = identity.get('id')
    host = getattr(protocol, 'host', None)
    if not identity or host is None:
        return None, None
    from .host import unwrap
    state = unwrap(host.dispatch('neyvia.cua.state', {'sessionId': str(identity)}, action_id=''))
    if not isinstance(state, dict):
        return None, None
    guard = ((state.get('agentDesktop') or {}).get('guard') or {}) if isinstance(state.get('agentDesktop'), dict) else {}
    session = state.get('session') if isinstance(state.get('session'), dict) else None
    return session, bool(guard.get('ok'))


def _check(protocol, name, args, value, before):
    if not isinstance(value, dict) or not isinstance(before, dict):
        return False
    service = _service(protocol)
    session = _session_of(service, args, value)
    if session is None and name in {'neyvia.cua.start_session', 'neyvia.cua.end_session'}:
        session, guard_ok = _dispatched_session(protocol, args, value)
        if name == 'neyvia.cua.end_session':
            return bool(session) and session.get('status') == 'ended'
        return bool(session) and session.get('status') == 'active' and guard_ok
    if session is None and name == 'neyvia.cua.action' and isinstance(before.get('dispatchedSeq'), int):
        session, guard_ok = _dispatched_session(protocol, args, value)
        if not session or session.get('status') != 'active' or not guard_ok:
            return False
        from .host import unwrap
        logged = unwrap(protocol.host.dispatch('neyvia.cua.log', {'sessionId': session['id'], 'since_seq': before['dispatchedSeq']},
                                               action_id=''))
        tool = str(args.get('tool') or '')
        return any(row.get('by') in {'agent', 'laya'} and row.get('tool') == tool and row.get('status') == 'ok'
                   for row in ((logged or {}).get('entries') or []))
    if name == 'neyvia.cua.end_session':
        return bool(session) and session['status'] == 'ended'
    if not session or session['status'] != 'active' or not _guard_ok(service):
        return False
    if name == 'neyvia.cua.start_session':
        return True
    if name == 'neyvia.cua.register_window':
        if value.get('registered') is not True:
            return False
        window = service.target(session, {'window_id': value.get('window_id')})
        return int(window['pid']) == int(value.get('pid'))
    # cua.action: the driver's own log has a new, successful row for this session and this tool.
    tool = str(args.get('tool') or '')
    return any(int(row.get('seq') or 0) > before['seq'] and row.get('sessionId') == session['id']
               and row.get('by') in {'agent', 'laya'} and row.get('tool') == tool and row.get('status') == 'ok'
               for row in list(service.log)[-200:])


OBSERVER = {
    'neyvia.cua.start_session': ('neyvia.cua.state+agent-desktop-guard', 'An active app-scoped session on the private agent desktop with the input guard intact'),
    'neyvia.cua.register_window': ('neyvia.cua.windows+agent-desktop-guard', "The window is this session's own launch on the agent desktop and is registered for Agent view"),
    'neyvia.cua.action': ('neyvia.cua.log+agent-desktop-guard', "The driver's log holds a new successful step of this tool for this session, guard intact"),
    'neyvia.cua.end_session': ('neyvia.cua.state', 'The session is ended'),
}


def checks_for(protocol, name, args):
    if name not in SUPPORTED:
        return []
    short = name.removeprefix('neyvia.cua.')

    def bind(arguments, value, previous):
        session = (value or {}).get('session') or arguments.get('sessionId') or 'new'
        return 'cua:' + str(session) + ':' + short

    def check(arguments, value, previous):
        try:
            return _check(protocol, name, arguments, value, previous)
        except (OSError, KeyError, TypeError, ValueError, RuntimeError, TimeoutError):
            return False
    observer, expectation = OBSERVER[name]
    return [{'name': 'effect-neyvia-cua-' + short.replace('_', '-'), 'observer': True, 'effect': True,
             'subjectKey': 'cua:' + str(args.get('sessionId') or 'new') + ':' + short, 'bindSubject': bind,
             'observerTool': observer, 'subject': deepcopy(args), 'expectation': expectation, 'check': check}]
