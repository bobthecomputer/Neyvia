"""Project package and affinity-bound native request observers for CL."""
from .effects import _call

SUPPORTED = {'neyvia.gamedev.setup', 'neyvia.gamedev.action', 'neyvia.gamedev.mod_pack', 'neyvia.gamedev.mod_create', 'neyvia.gamedev.mod_sandbox', 'neyvia.gamedev.mod_run', 'neyvia.gamedev.mod_film',
             'neyvia.gamedev.unity_change', 'neyvia.gamedev.unity_editor'}
READS = {'neyvia.gamedev.project_status', 'neyvia.gamedev.receipt', 'neyvia.gamedev.receipts', 'neyvia.gamedev.status', 'neyvia.gamedev.state', 'neyvia.gamedev.mod_inspect',
         'neyvia.gamedev.mod_target', 'neyvia.gamedev.mod_verify', 'neyvia.gamedev.mod_receipt', 'neyvia.gamedev.hashlink_observe', 'neyvia.gamedev.unity_status', 'neyvia.gamedev.unity_judge',
         'neyvia.gamedev.wait'}  # wait only polls the durable receipt
UNITY = {'neyvia.gamedev.unity_change', 'neyvia.gamedev.unity_editor'}
MOD_WORKFLOW = {'neyvia.gamedev.mod_create', 'neyvia.gamedev.mod_sandbox', 'neyvia.gamedev.mod_run'}


def readonly(name, args):
    return True if name in READS else None


def _workspace(protocol):
    import os
    from pathlib import Path
    return Path(os.environ.get('NEYVIA_GAMEDEV_WORKSPACE') or protocol.gateway.root).resolve()


def _mod_workflow_snapshot(protocol, name, args):
    from ..neyvia_game_mods import scoped
    key = 'projectPath' if name.endswith('.mod_create') else 'sandboxPath'
    try:
        folder = scoped(_workspace(protocol), args[key])
        occupied = folder.exists() and any(folder.iterdir())
    except (ValueError, KeyError, OSError):
        occupied = None
    if name.endswith('.mod_run'):
        receipt = folder / 'neyvia-run.json'
        return {'occupied': occupied, 'runReceiptMtime': receipt.stat().st_mtime if receipt.exists() else None}
    return {'occupied': occupied}


def _mod_workflow_check(protocol, name, arguments, value, previous):
    import json
    from pathlib import Path
    if name.endswith('.mod_create'):
        if previous.get('occupied') or not value.get('ok'):
            return False
        project = Path(value['projectPath'])
        manifest = project / 'neyvia-mod-project.json'
        if not manifest.is_file() or not (project / 'INSTALL.md').is_file():
            return False
        data = json.loads(manifest.read_text(encoding='utf-8'))
        inventory = _call(protocol, 'neyvia.gamedev.mod_inspect', {'projectPath': arguments['projectPath']})
        names = {row['path'] for row in inventory['files']}
        return data.get('id') == arguments['id'] and data.get('installed') is False and all(row['path'] in names for row in value.get('files') or [])
    if name.endswith('.mod_sandbox'):
        if previous.get('occupied') or not value.get('ok') or value.get('realGameTouched') is not False:
            return False
        receipt = Path(value['sandbox']) / 'neyvia-sandbox.json'
        if not receipt.is_file():
            return False
        data = json.loads(receipt.read_text(encoding='utf-8'))
        game = Path(data['game']).resolve()
        sandbox = Path(data['sandbox']).resolve()
        if sandbox == game or game in sandbox.parents or sandbox in game.parents:
            return False
        return data['package']['sha256'] == value['package']['sha256'] and all(Path(row['sandboxPath']).is_file() for row in data['applied'])
    receipt = Path(value['receiptPath'])
    if not receipt.is_file() or (previous.get('runReceiptMtime') is not None and receipt.stat().st_mtime <= previous['runReceiptMtime']):
        return False
    data = json.loads(receipt.read_text(encoding='utf-8'))
    if value.get('window') is not False or value.get('realGameTouched') is not False:
        return False
    return data['modLoaded'] == value['modLoaded'] and data['stoppedBy'] == value['stoppedBy'] and Path(value['logPath']).exists()


def _unity_check(protocol, name, arguments, value, previous):
    # A Unity change counts only as a new run of this intent that passed; the editor only as running with a connected session (or stopped).
    fresh = _call(protocol, 'neyvia.gamedev.unity_status', {'project': arguments['project'], 'runs': 0})
    if name.endswith('.unity_editor'):
        if arguments.get('action') == 'stop':
            return fresh['editor']['running'] is False
        sessions = fresh['sessions'] if isinstance(fresh['sessions'], list) else []
        return fresh['editor']['running'] is True and any(row.get('status') == 'connected' for row in sessions)
    last, before = fresh.get('last') or {}, (previous.get('last') or {}).get('run')
    return (last.get('run') != before and last.get('run') == value.get('run') and last.get('intent') == arguments['intent']
            and last.get('ok') is True and value.get('ok') is True)


def snapshot_for(protocol, name, args):
    if name in UNITY:
        return _call(protocol, 'neyvia.gamedev.unity_status', {'project': args['project'], 'runs': 0})
    if name in MOD_WORKFLOW:
        return _mod_workflow_snapshot(protocol, name, args)
    if name.endswith('.mod_pack'):
        from ..neyvia_game_mods import scoped
        root = protocol.gateway.root
        return {'inventory': _call(protocol, 'neyvia.gamedev.mod_inspect', {'projectPath': args['projectPath']}),
                'output': {'exists': scoped(root, args['path']).exists()}}
    if name.endswith('.setup'):
        return _call(protocol, 'neyvia.gamedev.project_status', args)
    return _call(protocol, 'neyvia.gamedev.sessions', {})


def checks_for(protocol, name, args):
    def verify(arguments, value, previous):
        if name in UNITY:
            return _unity_check(protocol, name, arguments, value, previous)
        if name in MOD_WORKFLOW:
            return _mod_workflow_check(protocol, name, arguments, value, previous)
        if name.endswith('.mod_pack'):
            import hashlib, json, zipfile
            from pathlib import Path
            inventory = _call(protocol, 'neyvia.gamedev.mod_inspect', {'projectPath': arguments['projectPath']})
            if previous['output']['exists'] or inventory != previous['inventory']:
                return False
            path = Path(value['path'])
            if path.stat().st_size > 260 * 1024 * 1024:
                return False
            digest = hashlib.sha256()
            with path.open('rb') as stream:
                for block in iter(lambda: stream.read(1024 * 1024), b''):
                    digest.update(block)
            if digest.hexdigest() != value.get('sha256') or value.get('installed') is not False:
                return False
            selected = {row['path']: row for row in inventory['files'] if row['path'] in arguments['files']}
            with zipfile.ZipFile(value['path']) as archive:
                if len(archive.namelist()) != len(arguments['files']) + 1 or set(archive.namelist()) != set(arguments['files']) | {'neyvia-mod.json'}:
                    return False
                from ..rea_game import _zip_read, MANIFEST_LIMIT, PACKAGE_FILE_LIMIT
                manifest = json.loads(_zip_read(archive, 'neyvia-mod.json', MANIFEST_LIMIT))
                if manifest != value['manifest'] or manifest['game'] != arguments['game'].strip():
                    return False
                rows = {row['path']: row for row in manifest['files']}
                return rows == selected and all(hashlib.sha256(_zip_read(archive, path, PACKAGE_FILE_LIMIT)).hexdigest() == row['sha256'] for path, row in selected.items())
        if name.endswith('.setup'):
            fresh = _call(protocol, 'neyvia.gamedev.project_status', arguments)
            return fresh['configured'] and fresh['engine'] == arguments['engine'] and fresh['projectPath'] == value.get('projectPath')
        identity = arguments.get('requestId') or value.get('requestId')
        if not identity:
            return False
        fresh = _call(protocol, 'neyvia.gamedev.receipt', {'requestId': identity})
        if (fresh.get('sessionId') != arguments['sessionId'] or fresh.get('action') != arguments['action']
                or fresh.get('args') != arguments.get('args', {})):
            return False
        if fresh['status'] in {'queued', 'running'}:
            return None
        return fresh['status'] == 'succeeded'
    return [{'name': 'native-project-effect', 'observer': True, 'effect': True,
             'deferred': name.endswith('.action'), 'subjectKey': name + ':' + str(args.get('requestId') or args.get('projectPath') or args.get('sandboxPath') or args.get('project')),
             'subject': dict(args), 'observerTool': 'neyvia.gamedev.unity_status' if name in UNITY else 'neyvia.gamedev.mod_inspect' if name.endswith(('.mod_pack', '.mod_create')) else 'neyvia.gamedev.mod_receipt' if name in MOD_WORKFLOW else 'neyvia.gamedev.receipt' if name.endswith('.action') else 'neyvia.gamedev.project_status',
             'expectation': 'Fresh package hashes or exact native completed operation; queue admission is pending',
             'check': verify}]
