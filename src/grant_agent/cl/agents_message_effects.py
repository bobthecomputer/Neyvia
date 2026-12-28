"""Observe the exact durable message/stop receipt, including idempotent replay."""
from __future__ import annotations

from ..agents_message import deliveries, delivery_record

SUPPORTED = {'neyvia.message', 'neyvia.agents.message'}


def readonly(name, args):
    return True if name in {'neyvia.agents.deliveries', 'neyvia.agents.thread'} else None


def snapshot_for(protocol, name, args):
    if args.get('action') == 'review':
        from ..ui_command_bus import bus_for
        return bus_for(protocol.gateway.work_root).get('chat-work:' + args.get('workId', ''))
    target = args.get('to') or args.get('childId')
    return deliveries(protocol.gateway.work_root, target) if target else None


def checks_for(protocol, name, args):
    if args.get('action') == 'review':
        def reviewed(arguments, value, previous):
            saved = snapshot_for(protocol, name, arguments) or {}
            entry = saved.get('handins', {}).get(str(arguments.get('workerId')), {})
            return bool(value.get('ok') and entry == value.get('handin')
                        and entry.get('runId') == arguments.get('expectedRunId')
                        and entry.get('scopeDigest') == arguments.get('scopeDigest')
                        and entry.get('status') == ('accepted' if arguments.get('decision') == 'accept' else 'rejected')
                        and (entry.get('review') or {}).get('reason') == arguments.get('text'))
        return [{'name': 'effect-worker-handin-reviewed', 'observer': True, 'effect': True,
                 'subjectKey': 'handin:' + str(args.get('workId')) + ':' + str(args.get('workerId')),
                 'observerTool': 'neyvia.agents.work_state', 'subject': {'workId': args.get('workId')},
                 'expectation': 'The main chat verdict is durably bound to this exact worker run, assignment and evidence',
                 'check': reviewed}]
    target = args.get('to') or args.get('childId')
    if not target or protocol.scope is not None and 'neyvia.agents.deliveries' not in protocol.scope:
        return []

    def verify(arguments, value, before):
        if not isinstance(value, dict) or not value.get('ok') or not value.get('requestId'):
            return False
        destination = arguments.get('to') or arguments.get('childId')
        from ..neyvia_workspace_tools import workspace_for
        from ..connected_sessions.authors import current_sender
        from ..agent_message_authority import message_sender
        broker = workspace_for(protocol.gateway.work_root).broker()
        principal = message_sender(broker, current_sender())
        receipt = delivery_record(protocol.gateway.work_root, value['requestId'], sender=principal)
        from ..connected_sessions.registry import parse_session_id
        parsed = parse_session_id(value.get('session'))
        exact = bool(parsed and destination in {value['session'], parsed[2], value.get('runId')})
        if parsed and not exact:
            # A helper's pending id (or a bare provider id) resolves to the chat the message actually went to.
            from ..agent_message_authority import resolve_destination
            try:
                exact = resolve_destination(broker, destination) == value['session']
            except PermissionError:
                exact = False
        return bool(receipt and exact and receipt.get('status') == 'delivered' and receipt.get('to') == value.get('session')
                    and receipt.get('text') == arguments['text']
                    and receipt.get('action') == arguments.get('action', 'message')
                    and receipt.get('runId') == value.get('runId')
                    and receipt.get('acknowledgement') == (value.get('receipt') or {}).get('acknowledgement')
                    and (arguments.get('action') == 'stop' or receipt.get('eventId') == value.get('eventId')))

    return [{'name': 'effect-agent-message-delivered', 'observer': True, 'effect': True,
             'subjectKey': 'agent-message:' + target,
             'bindSubject': lambda arguments, value, previous: 'agent-message:' + (arguments.get('to') or arguments['childId']),
             'observerTool': 'neyvia.agents.deliveries', 'subject': {'to': target, **({'requestId': args['requestId']} if args.get('requestId') else {})},
             'expectation': 'The exact request, writer, destination, text and action have a durable acknowledged delivery receipt',
             'check': verify}]
