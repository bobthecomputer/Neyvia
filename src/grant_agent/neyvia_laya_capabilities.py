"""Agent/App Factory/taste-loop access to bounded LAYA capabilities."""
from __future__ import annotations
import hashlib
import json
from pathlib import Path
import sqlite3
from . import laya_curriculum as curriculum
from . import laya_components as components

TEXT = {'type': 'string', 'maxLength': 16000}
DEFINITIONS = [
    ('laya.journey', 'Run a headless human preview journey: named clicks/taps, real keys, dictation readiness, settle and visible text. LAYA measures geometry after each step; reports and screenshots are retained.',
     {'url': TEXT, 'viewport': {'enum': ['desktop', 'phone']}, 'steps': {'type': 'array', 'maxItems': 100, 'items': {'type': 'object'}},
      'colorScheme': {'enum': ['light', 'dark']}, 'waitFor': TEXT, 'outputDir': TEXT}, ['url', 'steps']),
    ('laya.capture', 'Capture light or dark desktop/phone renders in a disposable headless context. Overrides settings replies only for capture, never saves the owner theme.',
     {'url': TEXT, 'colorScheme': {'enum': ['light', 'dark']}, 'waitFor': TEXT, 'outputDir': TEXT,
      'viewports': {'type': 'array', 'items': {'enum': ['desktop', 'phone']}, 'minItems': 1, 'maxItems': 2}}, ['url', 'colorScheme']),
    ('scene.transcribe', 'Transcribe one domain source through its registered adapter into a shared CL Scene.', {'domain': TEXT, 'source': {'type': 'object'}}, ['domain','source']),
    ('scene.vocabulary', 'Read the registered domain predicates and named fix patterns.', {'domain': TEXT}, ['domain']),
    ('laya.judge', 'Apply one shared predicate evaluator and instant episodic admission to a Scene. Out-of-repo callers may pass a raw scene with its domain and their own predicates (same shape, data only, never executed).',
     {'scene': {'type': 'object'}, 'user': TEXT, 'domain': TEXT, 'predicates': {'type': 'array', 'maxItems': 500, 'items': {'type': 'object'}},
      'record': {'type': 'boolean'}}, ['scene']),
    ('scene.improve', 'Apply only explicitly budgeted reversible adapter fixes; trading is human review only.', {'domain': TEXT, 'source': {'type': 'object'}, 'budget': {'type': 'object'}}, ['domain','source','budget']),
    ('scene.episode', 'Write a labelled Scene episode immediately without training.', {'scene': {'type': 'object'}, 'label': {}, 'reason': TEXT, 'source': TEXT, 'user': TEXT, 'layer': {'enum':['corrective','personal']}}, ['scene','label','reason','source']),
    ('laya.glance_contracts', 'Observe real headless DOM/canvas cases for the CL scene predicates.', {}, []),
    ('laya.glance', 'Apply the CL broken-UI vocabulary to a perception scene or immutable handle. Unknown facts request one model look.',
     {'scene': {'type': 'object'}, 'handle': TEXT, 'screenshot': TEXT, 'report': TEXT, 'fuzzy': {'type': 'boolean'}}, []),
    ('laya.layout.check', 'Read measured journey geometry without a model: icon centring, clipping, overlap and viewport overflow, with px numbers. Retained observations only, not later screen state.',
     {'report': TEXT}, ['report']),
    ('laya.glance_proof', 'Glance the recorded before/after fix captures from pixels alone: black PDF page, see-through panels, clipped composer chips.', {}, []),
    ('laya.glance_lesson', 'Teach one node instantly: broken adds the defect to similar text, fine suppresses a false alarm. No training.',
     {'scene': {'type': 'object'}, 'node': TEXT, 'predicate': {'enum': ['clipped-text', 'raw-error', 'encoded-path', 'internal-id', 'overlap', 'unreadable-contrast']},
      'label': {'enum': ['broken', 'fine']}, 'reason': TEXT, 'source': TEXT}, ['scene', 'node', 'predicate', 'label', 'reason', 'source']),
    ('laya.glance_learn', 'Write one labelled screenshot episode; no training or head consolidation.',
     {'screenshot': TEXT, 'label': {'enum': ['broken', 'fine']}, 'reason': TEXT, 'source': TEXT, 'surface': TEXT},
     ['screenshot', 'label', 'reason', 'source']),
    ('efficiency.laya_learn', 'Write a local lesson immediately; only its exact repeat is answered. For the domain "outcomes" the input is the step receipt itself, with its proofs and a true or false ok, and the label "success" or "failure".',
     {'domain': TEXT, 'input': {}, 'label': {}, 'source': TEXT, 'user': TEXT,
      'layer': {'type': 'string', 'enum': ['personal', 'corrective']}, 'weight': {'type': 'number', 'exclusiveMinimum': 0, 'maximum': 1}, 'evidence': {'type': 'object'}}, ['domain', 'input', 'label', 'source']),
    ('efficiency.laya_query', 'Answer an exact repeat from personal, then shared lessons; otherwise hand up with the nearest lessons named.',
     {'domain': TEXT, 'input': {}, 'user': TEXT, 'labels': {'type': 'array'}}, ['domain', 'input']),
    ('efficiency.laya_forget', 'Append a provenance tombstone, removing matching episodes from subsequent decisions.', {'source': TEXT}, ['source']),
    ('efficiency.laya_ingest', 'Ingest this PC\'s own votes and incoming label files with idempotent provenance.', {}, []),
    ('efficiency.laya_experience', 'Record weak kept/reverted, edit, acceptance, reask, route and verifier signals; never self-certifies a prediction.',
     {'domain': TEXT, 'input': {}, 'signal': TEXT, 'source': TEXT, 'user': TEXT, 'value': {}, 'elapsedSeconds': {'type': 'number'}}, ['domain', 'input', 'signal', 'source']),
    ('efficiency.laya_route', 'Search the manuals, actions and procedures whose words fit a request; a route taught for this request comes first. Search results are places to read, never a decision.',
     {'intent': TEXT, 'consultLaya': {'type': 'boolean'}}, ['intent']),
    ('efficiency.laya_outcome', 'Compare a step receipt with outcomes taught in this workspace. The receipt needs proofs and a true or false ok. Teach one with efficiency.laya_learn. It repeats an outcome only for a receipt that reports the same. From similar steps it names a known failure, and only when the receipt itself has ok false; otherwise it gives no estimate. A receipt is refused when a field name or a text in it has the usual form of a password, token, key, PIN or one-time code; other forms are not recognised. Never establishes completion authority.',
     {'receipt': {'type': 'object'}}, ['receipt']),
    ('efficiency.laya_training', 'Read what LAYA was fitted on, how it was measured and the fingerprints of its files. Does not start training.', {}, []),
    ('component.find', 'Find component patterns learned from allowed public sources; short notes and source/license attribution, no copied library code.',
     {'intent': TEXT, 'limit': {'type': 'integer', 'minimum': 1, 'maximum': 8}}, ['intent']),
    ('component.invent', 'Return one fixed example page (search, preview, keep, undo) whose optional sections depend on the patterns found for the request. It is not built from the request and is never a published component.',
     {'intent': TEXT, 'seed': {'type': 'integer', 'minimum': 0, 'maximum': 1000}}, ['intent']),
    ('component.feel', 'Review code or supplied rendered metrics, preserving separate corrective and personal layers. Caller measurements are not fresh host proof. A check that the text of the code cannot settle is named under notChecked.',
     {'code': {'type': 'string', 'maxLength': 200000}, 'render': {'type': 'object'}, 'intent': TEXT,
      'consultLaya': {'type': 'boolean'}}, []),
]


ENGINES = {'blender', 'godot', 'unity', 'roblox', 'laya3d'}
APPS = {'unity-run', 'roblox-run', 'security-scan', 'decompile'}
MOST_BYTES = 64 * 1024 * 1024  # of one picture


def scene_source(root, domain, source, *, build=False):
    """The source of a scene, read from this workspace: a relative path starts here, never in the program folder, and
    every file it names lies here."""
    base = Path(root)
    if domain == 'ui':
        return _screen(base, source)
    if domain in ENGINES:
        source = {k: v for k, v in source.items() if not k.startswith('_')}
        return {**source, 'root': str(base), 'domain': domain, '_allowBuild': build}
    # The tools of these apps work on projects and programs in any folder, and their judges give no text of a file away.
    find = _at if domain in APPS else _inside
    files = {key: str(find(base, source[key])) for key in ('path', 'file', 'video', 'project', 'place') if source.get(key)}
    brief = source.get('brief')
    if domain in {'video', 'video-edit'} and isinstance(brief, str) and brief.strip():  # only a film's brief may be a file
        files['brief'] = _inside(base, brief)
    elif isinstance(brief, dict):
        files['brief'] = {**brief, **{key: _inside(base, brief[key]) for key in ('brighterThan', 'warmerThan') if brief.get(key)}}
    return {**source, **files, 'root': str(base)}


def call(name, args, root=None, *, workspace=None):
    try:
        if name in {'laya.journey', 'laya.capture'}:
            return _preview_run(name, args, root)
        from .laya_instant import store
        from .laya_host import off
        base = Path(root or curriculum.REPO)
        switched_off = off(base)
        if switched_off and name in {'scene.episode', 'laya.glance_learn', 'laya.glance_lesson',
                                     *('efficiency.laya_' + act for act in ('query', 'outcome', 'learn', 'experience', 'ingest'))}:
            raise ValueError(switched_off)  # forgetting still works
        lessons = None if switched_off else base  # without them the exact rules still judge, and nothing is saved
        if isinstance(args.get('scene'), dict):
            args = {**args, 'scene': _screen(base, args['scene'])}
        if name in {'scene.transcribe','scene.vocabulary','laya.judge','scene.improve','scene.episode'}:
            from . import scene_core
            if name in {'scene.transcribe','scene.improve'}:
                args = {**args, 'source': scene_source(base, args['domain'], args['source'], build=name == 'scene.improve')}
            if name == 'scene.transcribe':
                source = args['source']
                if args['domain']=='ui' and 'layer' in source and 'source' in source:
                    if workspace is None:
                        raise ValueError('Live UI transcription requires the Neyvia workspace host')
                    from .neyvia_perception import observe
                    from . import manual_state
                    observed = observe(workspace, source)
                    source = manual_state.read(base / '.neyvia/perception', observed['handle'])['value']
                return scene_core.transcribe(args['domain'],source)
            if name == 'scene.vocabulary':
                return {'domain':args['domain'],'predicates':scene_core.vocabulary(args['domain'])}
            if name == 'laya.judge':
                if args.get('predicates') == []:  # judged by no rule, every scene would be fine
                    raise ValueError('Give at least one predicate, or leave "predicates" out to use the rules of the domain.')
                scene = args['scene']
                if scene.get('schema') != scene_core.SCHEMA or 'sha256' not in scene:
                    # A caller-transcribed raw scene (SDK seam): bind it here, judge it with its own predicates.
                    scene = scene_core.normalize(args.get('domain') or scene.get('domain'), scene)
                return scene_core.judge(scene,args.get('predicates'),root=lessons,user=args.get('user',''),
                                        record=args.get('record',True))
            if name == 'scene.improve':
                budget = args['budget']
                if args['domain']=='blender':  # Mesh repairs never trade away the rendered silhouette.
                    budget = {**budget, 'guards': {'silhouette_quality':'min', **budget.get('guards',{})}}
                result = scene_core.improve(args['domain'],args['source'],budget,root=base)
                if args['domain']=='laya3d':
                    from .scene_core.image_model import persist
                    result['modelPath']=persist(args['source'])
                return result
            return scene_core.episode(base,**args)
        if name == 'laya.glance_contracts':
            from .laya_glance_contracts import observe
            return observe()
        if name == 'laya.glance_proof':
            from .laya_glance_proof import run
            return run()
        if name == 'laya.glance_lesson':
            from . import laya_glance
            scene = laya_glance.transcribe(args['scene'])
            if all(node['id'] != args['node'] for node in scene['nodes']):
                raise ValueError(f"The scene has no node named {args['node']}.")
            return laya_glance.learn_node(base, scene, args['node'], args['predicate'], args['label'],
                                          args['reason'], args['source'])
        if name in {'laya.glance', 'laya.layout.check', 'laya.glance_learn'}:
            from . import laya_glance, manual_state
            screenshot = _inside(base, args['screenshot']) if args.get('screenshot') else None
            if name == 'laya.glance_learn':
                return laya_glance.learn(base, screenshot, args['label'], args['reason'], args['source'], surface=args.get('surface', ''))
            if args.get('scene') and args.get('handle') or not (args.get('scene') or args.get('handle') or screenshot or args.get('report')):
                raise ValueError('Supply one scene or perception handle, or a screenshot alone')
            scene = args.get('scene')
            if args.get('report'):
                report = json.loads(Path(_inside(base, args['report'])).read_text(encoding='utf-8'))
                scenes = [step['scene'] for step in report.get('steps', []) if step.get('scene')]
                if not scenes:
                    raise ValueError('Journey report contains no measured scenes')
                checks = [laya_glance.layout_glance(item) for item in scenes]
                return {'ok': True, 'schema': 'neyvia.journey-glance.v1', 'checks': len(checks),
                        # "passed" is written after the last step, so a journey without it broke off
                        'complete': 'passed' in report and len(checks) == len(report['steps']), 'journeyPassed': report.get('passed', False),
                        'failedSteps': [{'step': step['index'], 'action': step['action'],
                                         'error': step.get('error') or step.get('observationError')}
                                        for step in report.get('steps', []) if not step.get('ok')],
                        'broken': any(item['broken'] for item in checks) or (None if any(item['broken'] is None for item in checks) else False),
                        'unknown': [f'Step {i}: {why}' for i, item in enumerate(checks) for why in item['unknown']],
                        'findings': [dict(step=i, **f) for i, item in enumerate(checks) for f in item['findings']],
                        'glanceMs': sum(item['glanceMs'] for item in checks), 'source': str(args['report'])}
            if args.get('handle'):
                scene = manual_state.read(base / '.neyvia/perception', args['handle'])['value']
            return laya_glance.glance(scene, root=lessons, screenshot=screenshot, fuzzy=args.get('fuzzy', False))
        if name == 'efficiency.laya_outcome' or name in {'efficiency.laya_learn', 'efficiency.laya_query'} and args['domain'] == 'outcomes':
            return _outcome(store(str(root or curriculum.REPO)), name.rsplit('_', 1)[-1], args)
        if name in {'efficiency.laya_learn', 'efficiency.laya_query', 'efficiency.laya_experience'}:
            args = {**args, 'input': _pictures(base, args['input'])}
            if args['domain'] == 'outcomes':  # a whole receipt would be saved as it is, with every credential in it
                raise ValueError('Teach how a step ended with efficiency.laya_learn.')
        if name == 'efficiency.laya_forget':
            return store(str(root or curriculum.REPO)).forget(args['source'])
        if name in {'efficiency.laya_learn', 'efficiency.laya_query'}:
            return getattr(store(str(root or curriculum.REPO)), name.rsplit('_', 1)[-1])(**args)
        if name in {'efficiency.laya_ingest', 'efficiency.laya_experience'}:
            from . import laya_instant_ingest
            return getattr(laya_instant_ingest, name.rsplit('_', 1)[-1])(root or curriculum.REPO, **args)
        if name == 'efficiency.laya_route':
            if not switched_off:
                instant = store(str(root or curriculum.REPO)).query('routing', args['intent'])
                if not instant['escalate'] or instant.get('conflict'):
                    return instant
            return curriculum.route(args['intent'], args.get('consultLaya', False))
        if name == 'efficiency.laya_training':
            return _training()
        if name == 'component.find':
            result = components.find(args['intent'], args.get('limit', 4))
            for row in result['matches']:
                if 'renderRepresentation' in row:
                    row['renderRepresentation'] = {k: v for k, v in row['renderRepresentation'].items() if k != 'imageEmbedding'}
            return result
        if name == 'component.invent':
            return components.invent(args['intent'], args.get('seed', 0), root=root)
        if name == 'component.feel':
            return components.feel(args.get('code', ''), args.get('render'), args.get('intent', ''), root,
                                   args.get('consultLaya', False))
    except (OSError, ValueError, KeyError, ImportError, RuntimeError, StopIteration, sqlite3.Error) as exc:  # RuntimeError: an editor refused; StopIteration: a name was not found
        return {'available': False, 'escalate': True, 'accepted': False, 'reason': _why(exc)}
    raise KeyError(name)


def _outcome(lessons, act, args):
    """Teach or ask how a step ended. Both turn the receipt into the same line of text, so a lesson is found again."""
    receipt = args['receipt'] if act == 'outcome' else args['input']
    if not isinstance(receipt, dict) or act == 'learn' and not any(receipt.get(key) for key in ('toolId', 'tool', 'name')):
        raise ValueError('An outcome is taught and asked with the whole step receipt, as an object that names its tool.')
    line = curriculum.outcome_input(receipt)
    unproven = curriculum.unproven(receipt)
    if act == 'learn':
        if args['label'] not in ('success', 'failure'):
            raise ValueError('The label of an outcome is "success" or "failure".')
        return {**lessons.learn(**{**args, 'input': line}), **({'note': unproven} if unproven else {})}
    verdict = {} if unproven else lessons.query('outcomes', line, **{key: args[key] for key in ('user', 'labels') if key in args})
    return curriculum.checked_outcome(receipt, verdict)


def _why(exc):
    if isinstance(exc, ModuleNotFoundError) and exc.name:
        return f'This needs the Python package {exc.name}, which this copy of Neyvia does not include.'
    if isinstance(exc, KeyError):
        return f'Missing or unknown: {exc}'
    if isinstance(exc, StopIteration):  # a search by name that found nothing
        return 'The session or the part named here does not exist, or not any more. Start the session or read the scene again, and use the name it gives.'
    return str(exc)[:1000] or type(exc).__name__


def _at(base, path):
    if not path or not isinstance(path, (str, Path)):
        raise ValueError('A picture or another file is named by its path, as text.')
    return base.absolute() / Path(path).expanduser()


def _inside(base, path, *, exists=True):
    """An absolute path in this workspace, or a picture this chat was given."""
    from .neyvia_perception import confined
    path = _at(base, path)
    try:
        return str(confined(base, path))
    except FileNotFoundError:
        if exists:
            raise FileNotFoundError(f'There is no {path.name} at this place in the workspace.') from None
        return str(path.resolve())
    except ValueError:
        raise ValueError(f'LAYA reads only inside this workspace, and {path.name} is somewhere else. Copy it here first.') from None


def _pictures(base, value):
    """The input of a lesson. LAYA opens the pictures it names, at any depth, so they lie in this workspace."""
    from .laya_instant import _shown

    def here(path):
        checked = _inside(base, path)
        if not Path(checked).is_file() or Path(checked).stat().st_size > MOST_BYTES:  # reading a pipe never ends, and every other lesson waits
            raise ValueError(f'LAYA compares pictures of at most {MOST_BYTES >> 20} MB, and {Path(checked).name} is larger or no file.')
        return path if Path(path).is_absolute() else checked  # the path is part of what a saved lesson is found by
    if isinstance(value, dict) and set(value) == {'image'} and not isinstance(value['image'], list):
        return {'image': here(value['image'])}
    if isinstance(value, dict) and value.get('screenshotPath'):  # beside it, a path may start at the workspace
        value = {**value, **{key: here(value[key]) for key in ('image', 'screenshotPath') if value.get(key)}}
        if isinstance(value.get('screenshotPaths'), list):
            value['screenshotPaths'] = [here(path) for path in value['screenshotPaths']]
    for path in _shown(value):
        here(path)
    return value


def _screen(base, scene):
    """What a caller says is on a screen, as data. Its pictures lie in this workspace, and a folder of web sources
    (``tree``) is one a developer registered: rendering it builds it, which runs the programs inside it."""
    if 'tree' in scene:
        from .laya_ui_fix import require_registered
        for key in ('tree', 'runs'):  # built from, and written to
            if scene.get(key):
                require_registered(scene[key])
    sealed = 'sha256' in scene  # its checksum covers the path as it is written

    def here(path, **rule):
        checked = _inside(base, path, **rule)  # a relative path starts at the workspace, not where the app was started
        if sealed and not Path(path).is_absolute():
            raise ValueError('This scene is sealed by its checksum and names its picture by a relative path. '
                             'Transcribe it again with the full path of the picture.')
        return path if sealed else checked
    if scene.get('image'):
        scene = {**scene, 'image': here(scene['image'])}
    for key in ('provenance', 'source'):
        if isinstance(scene.get(key), dict) and scene[key].get('screenshotPath'):
            scene = {**scene, key: {**scene[key], 'screenshotPath': here(scene[key]['screenshotPath'], exists=False)}}
    for key in ('scene', 'state'):
        if isinstance(scene.get(key), dict):
            scene = {**scene, key: _screen(base, scene[key])}
    return scene


def _training():
    """Read from the files of this copy, so it is true for every copy."""
    from .laya_hooks import GATE
    from .laya_models import measured
    head = curriculum.load('layout-head')
    cases = {path.stem: sum(1 for line in path.open(encoding='utf-8') if line.strip())
             for path in sorted((curriculum.ARTIFACTS.parent / 'corpora').glob('*.jsonl'))}
    return {'areas': {'questions': measured(),
                      'pictures': {key: head[key] for key in ('encoder', 'cases', 'trainCases', 'calibrationCases', 'calibrationLowerBound',
                                                              'heldoutCases', 'heldoutAccuracy', 'heldoutPixelAuditPassed', 'sourceCounts')},
                      'memoryTestCases': cases or 'not included in this copy'},
            'gate': GATE, 'baseWeightsChanged': False,
            'artifacts': {path.name: hashlib.sha256(path.read_bytes()).hexdigest() for path in sorted(curriculum.ARTIFACTS.glob('*.json'))}}


def _preview_run(name, args, root):
    """Use the existing workspace gateway; isolate browser work from SDK event loops."""
    import importlib.util
    import os
    import subprocess
    import sys
    import uuid
    import re
    from urllib.parse import unquote, urlsplit
    from urllib.request import url2pathname
    if importlib.util.find_spec('playwright') is None:
        raise ValueError('This needs the Python package Playwright, which this copy of Neyvia does not include. '
                         'Open the page with the browser tools and look at it there.')
    base = Path(root or curriculum.REPO)
    requested = Path(args.get('outputDir') or '.neyvia/journeys/' + uuid.uuid4().hex)
    folder = (requested if requested.is_absolute() else base / requested).resolve()
    if not folder.is_relative_to(base.resolve()):
        raise ValueError('LAYA writes only inside this workspace. Give an outputDir inside it, or leave it out.')
    address = urlsplit(args['url'])
    if address.scheme == 'file':
        path = url2pathname(address.path)
        if address.netloc and address.netloc.casefold() != 'localhost':
            # "file://C:\page.html" and "file://server/page.html": the drive or computer stands where a host name
            # does, and the browser opens it, so it belongs to the path that is checked.
            host = unquote(address.netloc)
            path = ('' if re.match('[A-Za-z]:', host) else '//') + host + unquote(address.path)
        _inside(base, path)
    folder.mkdir(parents=True, exist_ok=True)
    manifest = {k: args[k] for k in ('url', 'viewport', 'viewports', 'steps', 'colorScheme', 'waitFor') if k in args}
    manifest['capture'] = name == 'laya.capture'
    if os.environ.get('NEYVIA_UI_BACKEND_URL'):
        # Host binding only; this is not a model-supplied sign-in destination.
        manifest['backendUrl'] = os.environ['NEYVIA_UI_BACKEND_URL']
    path = folder / 'preview-request.json'  # a web project may keep its own manifest.json here
    path.write_text(json.dumps(manifest), encoding='utf-8')
    env = {k: v for k, v in os.environ.items() if not k.upper().startswith('NEYVIA_')}
    command = [sys.executable, str(curriculum.REPO / 'scripts/human_journey.py'), '--manifest', str(path), '--output', str(folder)]
    from .subprocess_utils import hidden_windows_subprocess_kwargs
    report = folder / ('taste-report.json' if manifest['capture'] else 'journey-report.json')
    report.unlink(missing_ok=True)  # an earlier run in this folder says nothing about this one
    completed = subprocess.run(command, cwd=base, env=env, capture_output=True, text=True,
                               **hidden_windows_subprocess_kwargs())
    said = completed.stderr.strip()
    said = said[said.rfind('Error:') + 6:].strip() if 'Error:' in said else said[-250:]
    if not report.is_file():
        raise ValueError('The preview did not run: ' + said)
    result = json.loads(report.read_text(encoding='utf-8'))
    if manifest['capture']:
        return result
    if 'passed' not in result:  # written after each step, and the last one never came
        result.update(passed=False, stopped='The journey ended before its last step: ' + said)
    return {k: v for k, v in result.items() if k != 'steps'} | {
        'steps': [{k: v for k, v in step.items() if k not in {'scene', 'laya', 'visibleText'}} |
                  {'visibleText': step.get('visibleText', '')[:6000]} for step in result['steps']],
        'runnerExitCode': completed.returncode}
