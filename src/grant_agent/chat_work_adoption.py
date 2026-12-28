"""Owner-only, observational binding of existing sessions to an approved plan.

This does not equip an existing process with the plan's edit guard or grant it
new tools. Live actors are refused until a trusted guard-coverage producer exists.
"""
from __future__ import annotations

import copy
from pathlib import Path

from . import chat_work_guard as guard, chat_work_team as team, chat_work_transition as transition, orchestration_planner as planner
from .connected_sessions.registry import make_session_id, parse_session_id


def adopt(work, args, caller):
    scope = str((caller or {}).get('scope') or '')
    # An owner-authenticated transport is also used by workers. The host must
    # additionally attest an actual owner action; sender attribution is not it.
    if not (caller and caller.get('ownerChannel') is True and scope.startswith('http-owner:')
            and caller.get('ownerAuthorizedAdoption') is True):
        raise PermissionError('Adoption requires a server-attested owner action; owner transport alone is insufficient')
    request = args.get('requestId')
    entries = args.get('mapping')
    if not isinstance(request, str) or not 1 <= len(request.strip()) <= 240:
        raise ValueError('A stable requestId is required')
    if not isinstance(entries, list) or not entries:
        raise ValueError('Supply the complete worker mapping')
    mapping = {}
    for entry in entries:
        if not isinstance(entry, dict) or set(entry) != {'workerId', 'sessionId'}:
            raise ValueError('Each mapping needs only workerId and sessionId')
        worker, session = entry['workerId'], entry['sessionId']
        if not isinstance(worker, str) or not worker or not isinstance(session, str) or not session or worker in mapping:
            raise ValueError('Worker and session identities must be unique nonempty strings')
        mapping[worker] = session
    if len(set(mapping.values())) != len(mapping):
        raise ValueError('Session identities must be unique')
    with work.lock:
        row = work.load(args['workId'])
        key = transition._keys(row['id'], request)[1]
        saved = work.bus.get(key)
        if saved is not None:
            if saved.get('mapping') != mapping:
                raise ValueError('Request id already names a different mapping')
            path = team.board_path({**row, 'stateRoot': str(work.bus.root)})
            with transition.store_lock(work.bus), guard.locked(path):
                guard.require_settled(transition._strict_board(path))
                with work.bus.connect() as db:
                    record = transition._get(db, key)
                    current = transition._get(db, 'chat-work:' + row['id'])
                    if not record or record.get('status') != 'complete' or record.get('mapping') != mapping or not current or transition._mapping(current) != mapping:
                        raise PermissionError('Transition replay is unresolved or its mapping changed')
                    for wid, session in mapping.items():
                        if transition._get(db, 'chat-work-session:' + transition._digest(session)) != {'sessionId': session, 'workId': row['id'], 'workerId': wid}:
                            raise PermissionError('Transition replay index differs')
            return {'ok': True, 'status': 'replayed', 'requestId': request}
        if not row.get('decisionId') or not row.get('choice') or not row.get('approach') or row.get('status') not in {'running', 'paused'}:
            raise PermissionError('Adoption requires an existing approved, frozen plan')
        workers = row.get('workers') or []
        if set(mapping) != {str(w['id']) for w in workers}:
            raise ValueError('Mapping must contain every frozen worker exactly once')
        if row.get('mainChatId') in mapping.values():
            raise ValueError('The main chat cannot be its own worker')
        broker = work.service.broker()
        candidate = copy.deepcopy(row)
        for worker in candidate['workers']:
            wid = str(worker['id'])
            session = mapping[wid]
            parsed = parse_session_id(session)
            if not parsed or make_session_id(*parsed) != session or parsed[1] != broker.host['deviceId']:
                raise PermissionError('Session must be canonical and on this host')
            if worker.get('sessionId') or worker.get('runId') or worker.get('status') != 'pending':
                raise PermissionError('An existing worker binding or non-pending role cannot be replaced')
            if parsed[0] != worker.get('app'):
                raise PermissionError('Session app differs from the frozen role')
            run = broker.store.latest(session)
            if not run or run.get('sessionId') != session or not run.get('runId'):
                raise PermissionError('No authoritative saved run for the session')
            if run.get('state') != 'completed' or run.get('stopSource') or run.get('pendingRequest') or run.get('waiting'):
                raise PermissionError('Only independently finished, unblocked runs can be bound; live writers need guard proof')
            if not run.get('workspaceRoot') or Path(run['workspaceRoot']).resolve() != Path(worker.get('folder') or row['cwd']).resolve():
                raise PermissionError('The saved run has a different workspace')
            if run.get('model') != worker.get('model') or run.get('taskText') != worker.get('task'):
                raise PermissionError('The saved run does not match the frozen role model and task')
            expected_mode = 'read-only' if planner.contract(worker, row['cwd'])['readOnly'] else row.get('permissionMode')
            if not expected_mode or run.get('permissionMode') != expected_mode:
                raise PermissionError('The saved run grant differs from the frozen role grant')
            proof = run.get('runtimeRecovery') or {}
            if proof.get('processTreeStopped') is not True or proof.get('processTreeVerified') is not True:
                raise PermissionError('No trusted finished process-tree evidence; adoption remains blocked')
            process = run.get('agentProcess') or {}
            pid, birth = process.get('pid'), process.get('startedAt')
            if not isinstance(pid, int) or isinstance(pid, bool) or pid <= 0 or not isinstance(birth, (int, float)) or birth <= 0:
                raise PermissionError('The saved runtime has no PID and creation-time identity')
            try:
                import psutil
                from .chat_run_control import process_replaced
                psutil.Process(pid)
                same_lifetime = process_replaced(pid, birth) is not True
            except psutil.NoSuchProcess:
                pass
            except (psutil.Error, OSError) as exc:
                raise PermissionError('Could not establish the process state') from exc
            else:
                if same_lifetime:
                    raise PermissionError('The saved process lifetime is still present; adoption is refused')
            if any(r.get('sessionId') == session for r in broker.store.active()):
                raise PermissionError('The session has an active or waiting run')
            with broker._lock:
                if any(r.data.get('sessionId') == session for r in broker._live.values()):
                    raise PermissionError('The session still has a live broker actor')
            worker.update(sessionId=session, runId=run['runId'], status='needs_attention', adopted=True,
                          summary='Existing finished session bound for inspection; no turn was sent.')
        path = team.board_path({**row, 'stateRoot': str(work.bus.root)})
        board = transition._strict_board(path)
        guard.require_settled(board)
        result = transition.commit(work.bus, row, candidate, copy.deepcopy(board), request, mapping)
        return {'ok': result['status'] in {'completed', 'replayed'}, **result}
