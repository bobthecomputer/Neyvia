"""CL effects reread the main chat work record and its actual broker runs."""
from __future__ import annotations

import json
from pathlib import Path
import sqlite3

from ..learning_results import key
from ..state_recovery import database_address
from ..ui_command_bus import bus_for

SUPPORTED = {'neyvia.agents.work_plan', 'neyvia.agents.work_start', 'neyvia.agents.work_follow'}


def _chat(args):
    from ..chat_work import resolve_chat
    try:
        return resolve_chat(args.get('mainChatId'))  # "this" is the calling Claude Code chat
    except ValueError:
        return args.get('mainChatId')


def _identity(args):
    return args.get('workId') or key([_chat(args), args.get('requestId')])


def snapshot_for(protocol, name, args):
    return bus_for(protocol.gateway.root).get('chat-work:' + _identity(args))


def checks_for(protocol, name, args):
    def verify(arguments, value, previous):
        root = bus_for(protocol.gateway.root).root
        saved = snapshot_for(protocol, name, arguments)
        if not saved or not isinstance(value, dict) or value.get('id') != saved['id']:
            return False
        if name.endswith('work_plan') and (saved.get('mainChatId') != _chat(arguments) or
                                           any(saved.get(k) != arguments.get(k) for k in ('goal', 'idea'))):
            return False
        if any(len(w.get('summary', '')) > 700 for w in saved['workers']):
            return False
        path = Path(root) / '.agent_control/connected_chats.sqlite3'
        for worker in saved['workers']:
            if not worker.get('runId'):
                continue  # pending work is scheduled, never claimed as dispatched
            if not path.is_file():
                return False
            with sqlite3.connect(database_address(path), uri=True) as db:
                raw = db.execute('SELECT data FROM connected_session_runs WHERE run_id=?', (worker['runId'],)).fetchone()
            if not raw:
                return False
            run = json.loads(raw[0])
            if worker.get('sessionId') and run.get('sessionId') != worker['sessionId']:
                return False
            if worker['status'] == 'completed' and run['state'] != 'completed':
                return False
            if saved['status'] == 'stopped' and run['state'] in {'running', 'queued', 'waiting_approval', 'waiting_input'}:
                return False
        return saved.get('status') == value.get('status')

    return [{'name': 'main-chat-work-record', 'observer': True, 'effect': True,
             'subjectKey': 'chat-work:' + _identity(args), 'subject': dict(args),
             'observerTool': 'neyvia.agents.work_state',
             'expectation': 'The owning store contains this exact task and current worker references; completed reports agree with persisted broker runs.',
             'check': verify}]
