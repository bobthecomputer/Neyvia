"""Fresh provider owner observations; scheduling is never model completion."""
from __future__ import annotations

from copy import deepcopy
import json
import os
from pathlib import Path

from ..state_recovery import database_address
from .effects import _bus, _measure_file

SUPPORTED = {'neyvia.session.new', 'neyvia.claude.mods', 'codex.assets.import'}


def readonly(name, args):
    if name == 'neyvia.claude.runs' or name == 'neyvia.claude.mods' and 'enabled' not in args:
        return True
    return None


def _session_owner(protocol, args, sender=None, folder=None):
    from ..neyvia_workspace_tools import harness_mode
    from ..connected_sessions.broker import ConnectedBroker
    from ..connected_sessions.runs import request_fingerprint
    from ..connected_sessions.registry import normalize_app, parse_session_id, make_session_id
    from ..native_spawn_contracts import native_chat_model, spawn_parent
    from ..external_chat_inventory import _host
    app = normalize_app(args.get('app') or 'neyvia')
    if folder is None:
        from ..neyvia_workspace_tools import workspace_for
        from ..connected_sessions.folder_policy import preview
        route = preview(workspace_for(protocol.gateway.root).broker(), app, args['prompt'], args['requestId'],
                        cwd=args.get('folder'), mode=args.get('folderMode'))
        folder = route['path']
    folder = str(Path(folder).expanduser().resolve())
    parent = spawn_parent() or ''
    if parent and not parse_session_id(parent):
        parent = make_session_id('neyvia', _host()['deviceId'], parent)
    # Match the gateway's server-owned attribution without replacing an existing sender.
    from ..connected_sessions.authors import automation, sender_scope, Sender
    sender = sender or Sender('agent', spawn_parent() or args['requestId'], 'tool')
    with sender_scope(automation('mcp', str(protocol.gateway.work_scope or '')), replace=False):
        options = ConnectedBroker._turn_options({'model': native_chat_model(args.get('model')) if app == 'neyvia' else args.get('model'),
            'effort': args.get('effort'), 'parentSessionId': parent or None,
            'permissionMode': harness_mode(app, args.get('permissionMode') or 'read-only')}, sender=sender)
    fingerprint = request_fingerprint('new', [app, os.path.normcase(folder)], args['prompt'], options)
    return _bus(protocol).root, fingerprint, app, folder


def _import_manifest(protocol, args):
    from ..codex_import import CodexAssetImporter, _slug
    # An explicit source avoids silently choosing the user's private account.
    if not args.get('codexHome'):
        raise ValueError('CL asset import requires an explicit reviewed codexHome')
    importer = CodexAssetImporter(protocol.gateway.root, args['codexHome'])
    audit = importer.audit()
    audit.pop('generatedAt', None)
    audit.pop('mode', None)
    files = {}
    for skill in audit['personalSkills']:
        base = Path(skill['sourcePath']).parent
        accepted, _ = importer._safe_skill_files(base)
        for path in accepted:
            files['skills/' + _slug(skill['skillId']) + '/' + path.relative_to(base).as_posix()] = _measure_file(path)
    instructions = audit['globalInstructions']
    if instructions.get('present') and instructions.get('sizeBytes', 0) <= 2 * 1024 * 1024:
        files['instructions/AGENTS.md'] = _measure_file(Path(instructions['path']))
    return {'audit': audit, 'files': files}


def snapshot_for(protocol, name, args):
    if name == 'neyvia.session.new':
        _, fingerprint, _, folder = _session_owner(protocol, args)
        return {'fingerprint': fingerprint, 'folder': folder, 'sessions': deepcopy(_bus(protocol).get('sessions', {}))}
    if name == 'neyvia.claude.mods':
        return deepcopy(_bus(protocol).get('claudeCodeMods'))
    if name == 'codex.assets.import':
        return _import_manifest(protocol, args)
    return None


def _verify_session(protocol, args, value, before):
    import sqlite3
    root, fingerprint, app, folder = _session_owner(protocol, args, folder=before['folder'])
    if fingerprint != before['fingerprint']:
        return False
    # Read the persisted row, not the returned broker envelope or live cache.
    with sqlite3.connect(root / '.agent_control/connected_chats.sqlite3') as db:
        row = db.execute('SELECT data, fingerprint FROM connected_session_runs WHERE run_id=?', (args['requestId'],)).fetchone()
    if not row:
        return False
    # A native MCP worker forwards to the owner service. Its gateway scope names
    # the chat; the service records the authenticated loopback sender instead.
    # Bind the exact request to that server-owned admission receipt, not a
    # guessed identity or the returned launch envelope. Attribution grants no authority.
    from ..connected_sessions.authors import Sender
    principal = None
    authors = root / '.agent_control/connected_message_authors.sqlite3'
    if authors.is_file():
        with sqlite3.connect(database_address(authors), uri=True) as db:
            if db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='authors'").fetchone():
                principal = db.execute('SELECT author, sender_identity, sender_channel FROM authors '
                                       'WHERE run_id=? ORDER BY sent LIMIT 1', (args['requestId'],)).fetchone()
    _, admitted_fingerprint, _, _ = _session_owner(protocol, args, sender=Sender(*principal) if principal else None, folder=folder)
    if row[1] != admitted_fingerprint:
        return False
    saved = json.loads(row[0])
    run = value.get('run', {})
    identity = value.get('id')
    sessions = _bus(protocol).get('sessions', {})
    expected = {'id': identity, 'app': app, 'folder': folder}
    if not saved or not identity or identity not in {saved.get('sessionId'), saved.get('pendingSessionId')} or saved.get('app') != app:
        return False
    if saved.get('state') not in {'queued', 'running', 'waiting_approval', 'waiting_input', 'completed'}:
        return False
    if saved.get('workspaceRoot') != folder or saved.get('taskText') != args['prompt']:
        return False
    return (run.get('runId') == args['requestId'] and run.get('sessionId') == identity and
            all((sessions.get(identity) or {}).get(key) == item for key, item in expected.items()) and all(sessions.get(key) == row
                for key, row in before['sessions'].items() if key != identity))


def _verify_import(protocol, args, value, before):
    if _import_manifest(protocol, args) != before:
        return False
    root = Path(protocol.gateway.root).resolve() / '.agent_control/imports/codex'
    snapshot = Path(value['snapshotRoot']).resolve()
    snapshot.relative_to(root)
    catalog_path = snapshot / 'catalog.json'
    if Path(value['catalogPath']).resolve() != catalog_path:
        return False
    digest = _measure_file(catalog_path)['sha256']
    receipt = json.loads((snapshot / 'import-receipt.json').read_bytes())
    pointer = json.loads((root / 'latest.json').read_bytes())
    catalog = json.loads(catalog_path.read_bytes())
    # Gateway projections remove secret-named fields and localize dates. The
    # persisted owner receipt remains authoritative for those fields.
    stable = set(receipt) - {'secretsImported', 'createdAt'}
    if any(value.get(key) != receipt[key] for key in stable):
        return False
    if pointer.get('catalogPath') != str(catalog_path) or pointer.get('catalogSha256') != digest or value.get('catalogSha256') != digest:
        return False
    for relative, source in before['files'].items():
        target = snapshot / relative
        observed = _measure_file(target)
        if observed.get('sha256') != source['sha256'] or observed.get('bytes') != source['bytes']:
            return False
    actual = {path.relative_to(snapshot).as_posix() for path in snapshot.rglob('*') if path.is_file()}
    if actual != set(before['files']) | {'catalog.json', 'import-receipt.json'}:
        return False
    rows = catalog.get('importedSkills', [])
    return (len(rows) == value['importedSkillCount'] and all(row.get('enabled') is False and
            row.get('promotionState') == 'imported' for row in rows) and
            all(catalog.get(key) == item for key, item in before['audit'].items()) and receipt.get('secretsImported') is False and
            value.get('rawSessionsImported') is False)


def checks_for(protocol, name, args):
    if name not in SUPPORTED or readonly(name, args):
        return []

    def verify(arguments, value, previous):
        try:
            if name == 'neyvia.session.new':
                return _verify_session(protocol, arguments, value, previous)
            if name == 'codex.assets.import':
                return _verify_import(protocol, arguments, value, previous)
            from ..claude_code_mods import settings
            saved = _bus(protocol).get('claudeCodeMods', {})
            observed = settings(_bus(protocol))
            return (saved.get('enabled') is arguments['enabled'] and
                    observed.get('enabled') is arguments['enabled'] and
                    all(value.get(key) == item for key, item in observed.items()))
        except (OSError, ValueError, KeyError, TypeError):
            return False

    subject = ({'requestId': args['requestId'], 'app': args.get('app') or 'neyvia', 'folder': args.get('folder'), 'folderMode': args.get('folderMode')}
               if name == 'neyvia.session.new' else {'codexHome': args['codexHome']}
               if name == 'codex.assets.import' else {'enabled': args['enabled']})
    return [{'name': 'effect-' + name.removeprefix('neyvia.').replace('.', '-'),
             'observer': True, 'effect': True, 'subject': subject,
             'subjectKey': name + ':' + str(args.get('requestId') or args.get('codexHome') or 'workspace'),
             'observerTool': 'provider-owner-durable-state',
             'expectation': 'Fresh provider owner persistence matches the exact requested subject; no model outcome inferred',
             'check': verify}]
