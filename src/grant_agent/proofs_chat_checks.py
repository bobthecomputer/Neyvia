"""The sidebar CL contract: disposable data, production classification and paging."""
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import json

from . import chat_checks
from .ui_command_bus import bus_for, state_root
from .worker_wall import mark_walled


def self_check():
    with TemporaryDirectory(prefix='neyvia-checks-contract-') as folder:
        root = Path(folder)
        mark_walled(root)
        if state_root(root) != root.resolve():
            raise RuntimeError("Sidebar contract requires its own state folder")
        lane = root/'game'
        lane.mkdir()
        (lane/'PLAYABLE.json').write_text('{}')
        bus = bus_for(root)
        bus.put('checks:since', '2026-10-23T00:00:00Z')
        (root/'.agent_control/main_chat.json').write_text(json.dumps({'sessionId': 'main'}))
        rows = [{'id': i, 'cwd': str(lane if i == 'lane' else root), 'origin': 'user'}
                for i in ['user', 'proof', 'worker', 'main', 'lane', 'old-user']]
        requests = {'proof': 'integration-23oct-live-new-9', 'worker': 'chat-work-123-1',
                    'main': 'proof-main-9', 'lane': 'worker-check-9', 'old-user': 'proof-send-9'}
        def first(identity):
            return {'runId': requests.get(identity, 'ordinary-user-9'),
                    'startedAt': '2026-10-20T00:00:00Z' if identity == 'old-user' else '2026-10-23T15:00:00Z'}
        def listing(**kwargs):
            page = rows[kwargs['offset']:][:kwargs['limit']]
            return {'sessions': page, 'sources': [], 'nextOffset': None}
        broker = SimpleNamespace(root=root, store=SimpleNamespace(first_many=lambda ids: {i: first(i) for i in ids}), list_sessions=listing,
            new=lambda *a, **kw: {'sessionId': 'created-proof'})
        default = chat_checks.list_sessions(broker, {}, observe=False)
        assert [r['id'] for r in default['sessions']] == ['user', 'main', 'lane', 'old-user']
        page = chat_checks.list_sessions(broker, {'offset': 1, 'limit': 2}, observe=False)
        assert [r['id'] for r in page['sessions']] == ['main', 'lane']
        all_rows = chat_checks.list_sessions(broker, {'includeHarness': True}, observe=False)
        assert len(all_rows['sessions']) == 6
        assert bus.get('sessions')['worker']['origin'] == 'neyvia-harness'
        assert chat_checks.classify(broker, rows[1])['origin'] == 'neyvia-harness'
        assert not chat_checks.check_request('ordinary-user-improve-9')
        # A subsequent read does not need retained run history to keep checks hidden.
        broker.store.first_many = lambda _: {}
        assert [r['id'] for r in chat_checks.list_sessions(broker, {}, observe=False)['sessions']] == ['user', 'main', 'lane', 'old-user']
    return {'ok': True, 'contracts': ['sidebar.proof-chats-hidden'], 'checks': 8}


def plain_card(receipt):
    value = json.loads(Path(receipt).read_text())
    assert value['cardVisible'] and value['plainLead'] and value['jargonHidden']
    assert value['actions'] == ['Use', 'Keep yours', 'Mix them']  # each row's verb, in order
    assert value['whyRevealsReason'] and value['savedChoice'] and value['savedAfterReload']
    return {'ok': True, 'contracts': ['better-options.plain-choice-card'], 'receipt': str(receipt)}
