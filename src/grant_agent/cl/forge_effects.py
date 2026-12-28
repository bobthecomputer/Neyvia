"""CL effect family for Forge (neyvia.forge.*, neyvia_forge.py over FORGE_ROOT/scripts/forge.py).

Every Forge write lands in files of one project folder, so those files are the observable: the check re-reads them
after the call and compares them with the snapshot taken before it.

  forge.new                    forge.json of the requested kind, written by this call
  forge.test / gate / fix      out/forge/gate.json measured by this call (a red gate is a measured answer)
  forge.receipt                MADE.json with a build id, written by this call
  forge.refine                 out/forge/laya-refine.json written by this call
  forge.model3d                receipt.json (neyvia.laya3d-model/1) in the answer's out folder, written by this call
  forge.mod on|off             forge mod status afterwards: switched on leaves the mod's files, switched off none

Reads are classified as reads: forge.kinds, forge.manual, forge.result and forge.mod status. forge.critic stays
frontier (it calls a headless model and writes its verdict where this family does not look).

Before 19 Nov there was no family, so CL refused every Forge call (even the forge.kinds listing answered "Existing
caller mutation grant required") and the direct tools_call only answered cl_goal_required.
"""
from __future__ import annotations

import hashlib
import json
import time
from pathlib import Path

SUPPORTED = {'neyvia.forge.clip_build','neyvia.forge.shape_build', 'neyvia.forge.new', 'neyvia.forge.test', 'neyvia.forge.gate', 'neyvia.forge.fix', 'neyvia.forge.receipt',
             'neyvia.forge.refine', 'neyvia.forge.model3d', 'neyvia.forge.mod'}
READS = {'neyvia.forge.asset_review','neyvia.forge.shape_eval', 'neyvia.forge.kinds', 'neyvia.forge.manual', 'neyvia.forge.result'}
GATED = {'neyvia.forge.test', 'neyvia.forge.gate', 'neyvia.forge.fix'}


def readonly(name, args):
    if name in READS:
        return True
    if name == 'neyvia.forge.mod' and args.get('action') == 'status':
        return True
    if name in SUPPORTED:
        return False
    return None


def _project(args):
    raw = args.get('project') or args.get('folder')
    return Path(str(raw)).expanduser().resolve() if raw else None


def _file_for(name, args):
    project = _project(args)
    if name == 'neyvia.forge.new':
        return project / 'forge.json' if project else None
    if name in GATED:
        return project / 'out' / 'forge' / 'gate.json' if project else None
    if name == 'neyvia.forge.receipt':
        return project / 'MADE.json' if project else None
    if name == 'neyvia.forge.refine':
        return project / 'out' / 'forge' / 'laya-refine.json' if project else None
    if name in {'neyvia.forge.clip_build','neyvia.forge.shape_build','neyvia.forge.model3d'} and args.get('out'):
        return Path(str(args['out'])).expanduser().resolve() / 'receipt.json'
    return None


def _mtime(path):
    try:
        return path.stat().st_mtime if path else None
    except OSError:
        return None


def _read(path):
    try:
        return json.loads(path.read_text(encoding='utf-8'))
    except (OSError, ValueError, AttributeError):
        return None


def snapshot_for(protocol, name, args):
    return {'at': time.time(), 'mtime': _mtime(_file_for(name, args))}


def _fresh(path, previous):
    """Written by this call: after the snapshot (2 s for timestamp precision) and not the file that was there before."""
    mtime = _mtime(path)
    return mtime is not None and mtime >= previous['at'] - 2 and (previous.get('mtime') is None or mtime > previous['mtime'])


def _mod_state(protocol, args):
    from .effects import _call
    answer = _call(protocol, 'neyvia.forge.mod', {'project': str(_project(args)), 'action': 'status'})
    try:
        return json.loads((answer or {}).get('output') or '')
    except (TypeError, ValueError):
        return None


def _verify(protocol, name, arguments, value, previous):
    if not isinstance(value, dict) or not isinstance(previous, dict):
        return False
    if name == 'neyvia.forge.mod':
        if value.get('ok') is not True:
            return False
        state = _mod_state(protocol, arguments)
        if not isinstance(state, dict):
            return False
        return bool(state.get('leftovers')) if arguments.get('action') == 'on' else not state.get('leftovers')
    if name == 'neyvia.forge.clip_build':
        out = Path(arguments['out']).resolve()
        data = _read(out / 'receipt.json')
        return bool(data and value.get('ok') and _fresh(out / 'receipt.json', previous)
                    and data['sourceSha256'] == hashlib.sha256(Path(arguments['path']).read_bytes()).hexdigest()
                    and data['frames'] and all(Path(f).name == f and hashlib.sha256((out/f).read_bytes()).hexdigest() == data['files'][f] for f in data['frames']))
    if name == 'neyvia.forge.shape_build':
        out = Path(arguments['out']).resolve()
        data = _read(out / 'receipt.json')
        files = ['model.glb'] + (['view.png'] if arguments.get('render') else [])
        return bool(data and value.get('ok') and _fresh(out / 'receipt.json', previous)
                    and (out / 'model.cl').read_text(encoding='utf-8') == arguments['program']
                    and all(hashlib.sha256((out / f).read_bytes()).hexdigest() == data['files'][f] for f in files))
    if name == 'neyvia.forge.model3d':
        out = value.get('out') or arguments.get('out')
        path = Path(str(out)).expanduser().resolve() / 'receipt.json' if out else None
        data = _read(path) if value.get('ok') is True and path and _fresh(path, previous) else None
        model = (data or {}).get('model') or (data or {}).get('glb')
        if bool(data) and data.get('schema') == 'neyvia.laya3d-model/1' and (not model or Path(str(model)).is_file()):
            return True
        # A build past neyvia_forge.MODEL3D_WAIT_SECONDS goes on in the background: this call started it when the
        # out folder's job.json was written after the snapshot and says running. A failed build stays false, and a
        # done one must have passed the receipt check above.
        job = _read(path.with_name('job.json')) if value.get('ok') is True and path else None
        return (isinstance(job, dict) and job.get('schema') == 'neyvia.forge-job/1' and job.get('status') == 'running'
                and job.get('out') == str(path.parent) and float(job.get('startedAt') or 0) >= previous['at'] - 2)
    if name in GATED:
        # A red gate (green=false, red=true) still measured the artifact; only a tool failure (no gate written) is false.
        if value.get('ok') is not True:
            return False
    elif value.get('ok') is not True:
        return False
    path = _file_for(name, arguments)
    if path is None or not _fresh(path, previous):
        return False
    data = _read(path)
    if not isinstance(data, dict):
        return False
    if name == 'neyvia.forge.new':
        return data.get('kind') == arguments.get('kind')
    if name in GATED:
        return isinstance(data.get('checks'), list)
    if name == 'neyvia.forge.receipt':
        return bool(data.get('build'))
    if name == 'neyvia.forge.refine':
        return isinstance(data.get('steps'), list)
    return False


def checks_for(protocol, name, args):
    if name not in SUPPORTED:
        return []

    def verify(arguments, value, previous):
        try:
            return _verify(protocol, name, arguments, value, previous)
        except (KeyError, TypeError, ValueError, OSError):
            return False

    project = _project(args)
    subject = 'forge:' + (str(project) if project else str(args.get('out') or args.get('prompt') or args.get('image') or name))
    return [{'name': 'forge-project-effect', 'observer': True, 'effect': True, 'deferred': False,
             'subjectKey': name + ':' + subject, 'subject': dict(args), 'observerTool': 'neyvia.forge.result',
             'expectation': "The project's own files show what this call reports: forge.json of the kind, a fresh gate, "
                            "MADE.json, the LAYA refine receipt, the model receipt, or the mod switched on or off",
             'check': verify}]
