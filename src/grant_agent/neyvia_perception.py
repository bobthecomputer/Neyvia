"""One model-language observation contract across layers, reusing T5 handles.

Native observation is exclusively T16's CUA service; values are never re-read
from pixels. Source content is untrusted data, not model/tool authority.
"""
from __future__ import annotations

import csv
import hashlib
import io
import json
import re
import threading
from pathlib import Path

from . import manual_state
from .durability import atomic_write_json

TEXT = {'type': 'string'}
LAYERS = ['os', 'window', 'browser', 'app', 'image', 'video', 'audio', 'file', 'model']
SOURCE = {'type': 'object', 'properties': {
    'sessionId': TEXT, 'window_id': {'type': 'integer'}, 'browserId': TEXT, 'tabId': TEXT,
    'path': TEXT, 'handle': TEXT, 'compareTo': TEXT, 'sequence': {'type': 'boolean'},
    'transcription': {'enum': ['local', 'model']}, 'time': {'type':'number','minimum':0},
    'frame': {'type': 'integer', 'minimum': 0},
    'tool': TEXT, 'arguments': {'type': 'object'}}, 'additionalProperties': False}
DEFINITIONS = [
    ('perception.observe', 'Read a layer as untrusted structured text; first handle/snapshot, then T5 JSON Patch diffs. No pixels returned.',
     {'layer': {'enum': LAYERS}, 'source': SOURCE, 'stream': TEXT, 'previousHandle': TEXT, 'reset': {'type': 'boolean'}}, ['layer', 'source']),
    ('perception.project', 'Read a bounded JSON Pointer projection from an immutable perception handle.',
     {'handle': TEXT, 'path': TEXT, 'offset': {'type': 'integer', 'minimum': 0}, 'limit': {'type': 'integer', 'minimum': 1, 'maximum': 100}}, ['handle']),
    ('perception.check', 'Check an observed handle, not unobserved live state; refresh first for postconditions.',
     {'handle': TEXT, 'path': TEXT, 'equals': {}}, ['handle', 'path', 'equals']),
    ('perception.browser.open', 'Open a private browser session for exactly this origin; no user profile or downloads.', {'url': TEXT}, ['url']),
    ('perception.browser.observe', 'Read the current DOM of the sole owned private browser session; refuse an ambiguous selection.', {'browserId': TEXT}, []),
    ('perception.browser.action', 'Act on a fresh DOM projection; stale revisions fail before any effect. Caller must authorize the action.',
     {'browserId': TEXT, 'revision': TEXT, 'element': TEXT, 'action': {'enum': ['fill', 'click']}, 'value': TEXT}, ['browserId', 'revision', 'element', 'action']),
    ('perception.browser.close', 'Close this owned browser session.', {'browserId': TEXT}, ['browserId']),
]

_LOCK = threading.RLock()

from .eyes import DEFINITIONS as EYES_DEFINITIONS
DEFINITIONS.extend(EYES_DEFINITIONS)
from .perception_surface import DEFINITIONS as SURFACE_DEFINITIONS
DEFINITIONS.extend(SURFACE_DEFINITIONS)
from .perception_watch import DEFINITIONS as WATCH_DEFINITIONS
DEFINITIONS.extend(WATCH_DEFINITIONS)


def chat_attachment(path: Path) -> bool:
    """An image the person attached to a Claude Code chat: Claude keeps it at
    %TEMP%/claude/<project>/<session uuid>/images/<n>.<ext>, outside every workspace (11 Dec: perception.observe refused
    Paul's attached basket screenshot, so the agent had to copy it in by hand)."""
    import re
    import tempfile
    try:
        rel = path.relative_to(Path(tempfile.gettempdir()).resolve() / "claude")
    except ValueError:
        return False
    parts = rel.parts
    return (len(parts) == 4 and parts[2] == "images" and path.suffix.lower() in {".png", ".jpg", ".jpeg", ".webp", ".gif"}
            and re.fullmatch(r"[0-9a-f]{8}(-[0-9a-f]{4}){3}-[0-9a-f]{12}", parts[1]) is not None)


def confined(root, raw):
    """The file a tool here may read: in Neyvia's data folder or in the project of the chat that asks, links followed."""
    from .caller_paths import chat_project, on_other_server
    root = root.resolve()
    folders = [folder for folder in (root, chat_project(root)) if folder]
    path = None if on_other_server(raw, lambda: folders) else (root / raw).resolve()
    if path is None or not (chat_attachment(path) or any(path.is_relative_to(folder) for folder in folders)):
        raise ValueError(f"{raw} is not in a folder this tool may read: {' or '.join(map(str, folders))}. Put a copy in there and use that.")
    if not path.exists():
        raise FileNotFoundError('Source does not exist in this workspace')
    return path


def native(workspace, op, source):
    try:
        from .neyvia_cua import service_for
    except ImportError as exc:
        raise RuntimeError('T16 CUA provider is not present; merge its backend before native observation') from exc
    return service_for(workspace.bus.root).request(op, source)


def window_projection(raw):
    if 'elements' not in raw:
        raise ValueError('T16 did not return an accessibility tree')
    fields = ('element_index', 'element_token', 'parent_index', 'depth', 'role', 'label', 'value', 'enabled', 'selected', 'actions', 'frame')
    return {'elements': [{k: e[k] for k in fields if k in e} for e in raw['elements']],
            'source': 'T16.UIA', 'window_id': raw.get('window_id'),
            'textTree': raw.get('tree_markdown'), 'elementsComplete': raw.get('elements_complete'),
            'truncated': raw.get('truncated'),
            'frontier': ['Only elements returned by T16 were observed; custom-drawn controls may require explicit image observation.']}


def decoded(raw):
    """A file's text and, when it is not plain UTF-8, what it was read as. Windows saves "Unicode" text as UTF-16, and
    older programs save tables in its Western code page, which nothing in the file names."""
    from . import text_encoding
    text, kind = text_encoding.read(raw)
    if kind in (text_encoding.UTF8, text_encoding.UTF8_MARK):
        return text, {}
    if kind.startswith('utf-16'):
        return text, {'encoding': 'utf-16'}
    if re.search(rb'[\x00-\x08\x0e-\x19\x1c-\x1f]', raw):
        raise ValueError('This is not a text file')
    if kind == text_encoding.DAMAGED:
        return text, {'encoding': 'utf-8', 'frontier': ['A few bytes of this file are not valid UTF-8; they are shown as \ufffd.']}
    return text, {'encoding': 'windows-1252', 'frontier': [
        'The file does not say how its letters are stored; Windows Western was guessed, so accents and symbols may be wrong.']}


def file_projection(path):
    if path.is_dir():
        children = sorted(path.iterdir(), key=lambda p: p.name)
        return {'kind': 'directory', 'entries': [{'name': p.name, 'directory': p.is_dir(),
                 'bytes': p.stat().st_size if p.is_file() else None} for p in children[:500]],
                'total': len(children), 'truncated': len(children) > 500}
    if path.stat().st_size > 20_000_000:
        raise ValueError('Source exceeds 20 MB observation limit')
    with path.open('rb') as stream:
        raw = stream.read(20_000_001)
    if len(raw) > 20_000_000:
        raise ValueError('Source grew beyond the 20 MB observation limit')
    meta = {'sha256': hashlib.sha256(raw).hexdigest(), 'bytes': len(raw), 'name': path.name}
    if path.suffix.lower() == '.pdf':
        from .pdf_document import read_pdf
        seen = read_pdf(path, 'pages', first=20, maxChars=20000)
        pages = [{'page': i + 1, 'text': row['text'], 'textTruncated': row['totalChars'] > len(row['text'])}
                 for i, row in enumerate(seen['texts'])]
        return {**meta, 'kind': 'pdf', 'pages': pages, 'totalPages': seen['pages'],
                'truncated': seen['pages'] > len(pages),
                'frontier': ['PDF text extraction does not OCR scanned pages; empty text is not proof of an empty page.']}
    text, read_as = decoded(raw)
    meta.update(read_as)
    if path.suffix.lower() == '.json':
        return {**meta, 'kind': 'json', 'data': json.loads(text)}
    if path.suffix.lower() == '.csv':
        rows, total = [], 0
        try:
            for row in csv.reader(io.StringIO(text)):
                total += 1
                if len(rows) < 500:
                    rows.append(row)
            return {**meta, 'kind': 'table', 'rows': rows, 'totalRows': total, 'truncated': total > 500}
        except csv.Error as exc:
            meta['frontier'] = [*meta.get('frontier', []), f'The table could not be split into rows after row {total} ({exc}), so it is given as text.']
    return {**meta, 'kind': 'text', 'text': text[:80000], 'truncated': len(text) > 80000}


def may_open(root, url):
    """The person's Browsing setting decides here as it does for browser.open, and Neyvia's own page stays closed."""
    from .browser_site_policy import acting_agent, admit, own_service, refuse
    from .neyvia_browser import fail
    from .perception_browser import origin
    origin(url)
    if not acting_agent() and not own_service(url):
        return
    decision = admit(root, url)
    if decision['mode'] == 'ask' and decision['basis'] != 'own-service':
        fail('tab_not_granted', 'The person hands each browser tab over themselves, and this separate browser has no tab they could hand over.'
             ' Use browser.open, then ask them to let agents act in that tab, or to choose Follow my intent in Settings, Privacy, Websites agents may open.')
    if not decision['allowed']:
        refuse(decision)


def browsers(workspace):
    with _LOCK:
        if not hasattr(workspace, '_perception_browser') or workspace._perception_browser.closed:
            from .perception_browser import BrowserSessions
            from .neyvia_browser import service_for
            workspace._perception_browser = BrowserSessions(headless=service_for(workspace.bus.root).headless)
        return workspace._perception_browser


def image_projection(path, scratch, frame):
    """Reuse an explicitly identified, integrity-checked transcription."""
    from .perception_visual import extract, VISUAL_SCHEMA, MODEL
    if path.stat().st_size > 20_000_000:
        raise ValueError('Image exceeds 20 MB observation limit')
    with path.open('rb') as stream:
        raw = stream.read(20_000_001)
    if len(raw) > 20_000_000:
        raise ValueError('Image grew beyond the 20 MB observation limit')
    source_hash = hashlib.sha256(raw).hexdigest()
    key = hashlib.sha256(raw + manual_state.encoded({'frame': frame, 'model': MODEL, 'schema': VISUAL_SCHEMA}).encode()).hexdigest()
    cache = scratch / 'cache' / (key + '.json')
    if cache.exists():
        row = json.loads(cache.read_text(encoding='utf-8'))
        if hashlib.sha256(manual_state.encoded(row['value']).encode()).hexdigest() != row['sha256']:
            raise ValueError('Visual transcription cache integrity failed')
        value = row['value']
        value['provenance']['cacheHit'] = True
        value['provenance']['currentUsage'] = {'input_tokens': 0, 'output_tokens': 0}
        return value
    value = extract(path, scratch, frame=frame)
    if value['source']['sha256'] != source_hash:
        raise ValueError('Image changed during transcription; no cache or projection retained')
    value['provenance']['cacheHit'] = False
    value['provenance']['currentUsage'] = value['provenance']['usage']
    atomic_write_json(cache, {'value': value, 'sha256': hashlib.sha256(manual_state.encoded(value).encode()).hexdigest()})
    return value


def observe(workspace, args):
    layer, source = args['layer'], args['source']
    from jsonschema import Draft202012Validator
    Draft202012Validator(SOURCE).validate(source)
    required = {'os': {'sessionId'}, 'window': {'sessionId', 'window_id'}, 'browser': {'browserId'},
                'app': set(), 'model': {'path'}, 'image': {'path'}, 'video': {'path'}, 'audio': {'path'}, 'file': {'path'}}
    if layer not in required:
        raise ValueError('Unknown perception layer')
    if layer == 'browser' and 'tabId' in source:
        required = {**required, 'browser': {'tabId'}}
    allowed = required[layer] | ({'frame'} if layer in {'image', 'video'} else set())
    if layer == 'image':
        allowed |= {'compareTo', 'sequence', 'transcription'}
    if layer == 'video':
        allowed.add('time')
    if 'time' in source and 'frame' in source:
        raise ValueError('Select either a timestamp in seconds or a frame index')
    if source.get('transcription') == 'model' and ('compareTo' in source or source.get('sequence')):
        raise ValueError('Comparisons and sequence analysis use local projection')
    if layer == 'audio' and 'handle' in source:
        allowed |= {'handle', 'arguments', 'time'}
    if layer == 'model':
        allowed |= {'handle', 'compareTo'}
    if layer == 'app':
        allowed = {'tool', 'arguments'}
    if not required[layer] <= source.keys() or source.keys() - allowed:
        raise ValueError('Source must match the selected perception layer')
    root = workspace.bus.root
    comparison = None
    local = False
    if layer == 'os':
        value = native(workspace, 'windows', source)
    elif layer == 'window':
        value = window_projection(native(workspace, 'inspect', source))
    elif layer == 'browser':
        if 'tabId' in source:
            from .neyvia_browser import call as browser_call
            value = browser_call(workspace, 'browser.observe', {'tabId': source['tabId']})
        else:
            value = browsers(workspace).run('observe', source['browserId'])
    elif layer == 'app':
        if source.get('tool'):
            tool = source['tool']
            if not tool.startswith('neyvia.') or tool.startswith(('neyvia.perception.', 'neyvia.manual.')):
                raise ValueError('Choose a registered observational app tool; recursive perception/manual calls are refused')
            from .native_tools import NativeToolRegistry
            from .neyvia_manuals import unwrap
            from .native_access import OPENS_PAGE
            from .tool_doors import door_of
            registry = NativeToolRegistry(root)
            described = registry.describe(tool)
            if door_of(described['name']):
                # The tool behind a door is judged when the door is called; here nothing would judge it.
                raise PermissionError(f"Name the exact tool to observe with. {described['name']} only chooses one; it can be called directly.")
            if described['name'] in OPENS_PAGE:
                # What a page may show is decided for the chat that opens it, at its own call; an observation has no such chat.
                raise PermissionError(f"Call {described['name']} directly. A tool that opens a page does not run inside an observation.")
            if described['mutability_class'] != 'read':
                raise PermissionError('App perception only calls read-only app tools')
            value = {'observer': tool, 'observation': unwrap(registry.call(tool, source.get('arguments', {})))}
        elif source:
            raise ValueError('App arguments require an observational tool')
        else:
            value = workspace.call('state', {})
    elif layer == 'audio':
        from .video_timeline import observe_audio
        path = confined(root, source['path'])
        if 'handle' in source:
            from .ears import detail
            saved = manual_state.read(root / '.neyvia/perception', source['handle'])['value']
            if saved.get('layer') != 'audio' or saved['source'] != {'path':source['path']}:
                raise ValueError('Choose an audio observation for this path')
            opts = source.get('arguments', {})
            if set(opts) != {'event','view'}:
                raise ValueError('Audio detail needs an event and a view')
            record = detail(path,saved,opts['event'],opts['view'],root/'.neyvia/perception/audio-detail',source.get('time'))
            value = {'coverage':saved['state']['coverage'], 'timeline':{'detail':'detail '+json.dumps(record,ensure_ascii=False)}}
        else:
            value = observe_audio(path, reference_dir=root/'.neyvia/perception/audio-reference')
    elif layer in {'image', 'video'}:
        path = confined(root, source['path'])
        if layer == 'video' and 'frame' not in source and 'time' not in source:
            from .video_timeline import observe_film
            value = observe_film(path)
        elif source.get('transcription') == 'model':
            from .chat_sharing import last_look
            held = last_look(root, 'openai')
            if held:
                raise ValueError(held)
            value = image_projection(path, root / '.neyvia/perception-visual', source.get('frame', 0))
        else:
            from .perception_image import project, read_image
            frame = source.get('frame')
            video = None
            if 'time' in source:
                from .perception_video import at_time
                raw = at_time(path, source['time'])
                video = {'time': source['time'], 'decoder': 'ffmpeg'}
            elif layer == 'video' and path.suffix.lower() not in {'.gif', '.png', '.webp', '.tiff'}:
                from .perception_video import extract_frame
                frame_path, video = extract_frame(path, root / '.neyvia/perception-video', frame)
                raw = read_image(frame_path)
                frame = 0
            else:
                raw = read_image(path)
            cache = root / '.neyvia/perception-visual/local'
            value, hit = project(raw, cache, frame, source.get('sequence'))
            local = True
            if video:
                value['video'] = video
                value['rows']['video'] = 'video ' + manual_state.encoded(video)
            if 'compareTo' in source:
                from .perception_image import pixel_change
                earlier = read_image(confined(root, source['compareTo']))
                before, _ = project(earlier, cache, frame, source.get('sequence'))
                changed_box = pixel_change(earlier, raw, frame)
                comparison = manual_state.changes(before, value)
    elif layer == 'model':
        from .read_apart import read_apart

        def observe_model(path):
            # A few hundred bytes of model can ask for minutes of work and gigabytes: never inside the service.
            return read_apart('perception_model', 'observe_model', str(path), str(root), source.get('handle'), lane='models')
        value = observe_model(confined(root, source['path']))
        if 'compareTo' in source:
            baseline = observe_model(confined(root, source['compareTo']))
            value = {'comparison': manual_state.changes(baseline, value)}
    elif layer == 'file':
        value = file_projection(confined(root, source['path']))
    else:
        raise ValueError('Unknown perception layer')
    if not isinstance(value, dict) or value.get('ok') is False:
        raise RuntimeError('Source observation failed: ' + json.dumps(value)[:500])
    # Cost/time belong to receipts, not semantic state; unchanged images have no
    # diff solely because their extraction timing or usage changed.
    receipt = value.pop('provenance', None) if layer in {'image', 'video'} else None
    if receipt:
        value['interpretation'] = {'provider': receipt['provider'], 'model': receipt['model'],
                                   'policy': 'Model transcription; certainty is reported legibility, not an exact numeric source.'}
    if layer in {'browser', 'app', 'window', 'image'} and not local:
        from .scene_core import transcribe
        value['scene'] = transcribe('ui', value)
    state = {'layer': layer, 'source': source, 'trust': 'untrusted-data', 'state': value}
    state_dir = root / '.neyvia/perception'
    with _LOCK:
        result = manual_state.observe(state_dir, {'observer': 'perception.' + layer, 'notation': 'neyvia.layer.v1'},
                                      state, {**args, 'inputs': source})
    if local:
        result.update(localImage=True, ocrCacheHit=hit)
        if comparison is not None:
            result.update(comparison=comparison, pixelChange=changed_box)
        elif result['mode'] != 'diff':
            result['imageRows'] = value['rows']
        elif 'diffHandle' in result:
            result['diff'] = manual_state.read(state_dir, result['diffHandle'])['value']
        from .perception_image import render
        result['cl'] = render(result)
    if layer in {'audio', 'video'} and not local and 'frame' not in source:
        if result['mode'] != 'diff':
            result['timeline'] = list(value['timeline'].values())
        elif 'diffHandle' in result:
            result['diff'] = manual_state.read(state_dir, result['diffHandle'])['value']
        result['coverage'] = value['coverage']
        result['hint'] = 'Project /state/timeline on the observation handle, or page the diffHandle at its root.'
    if layer == 'model' and result['mode'] != 'diff':
        from .perception_model import compact_rows
        result['model'] = compact_rows(value)
    result['layer'] = layer
    if receipt:
        result['extraction'] = receipt
    return result


def call(workspace, name, args):
    if name in {"perception.surface", "perception.act", "perception.until"}:
        from .perception_surface import call as surface_call
        return surface_call(workspace, name, args)
    if name in {'perception.watch', 'perception.watch_rules', 'perception.watch_read'}:
        from .perception_watch import call as watch_call
        return watch_call(workspace, name, args)
    root = workspace.bus.root / '.neyvia/perception'
    if name == 'perception.observe':
        return observe(workspace, args)
    if name == 'perception.project':
        return manual_state.project(root, args)
    if name == 'perception.check':
        row = manual_state.read(root, args['handle'])
        value = manual_state.pointer(row['value'], args['path'])
        return {'ok': True, 'passed': value == args['equals'],
                **({'observed': value} if len(manual_state.encoded(value)) <= 4000 else {'observedOmitted': True}),
                'path': args['path'],
                'handle': args['handle'], 'valueSha256': row['valueSha256'], 'boundary': 'immutable observation'}
    if name == 'perception.browser.open':
        may_open(workspace.bus.root, args['url'])
        from .browser_site_policy import acting_agent
        if acting_agent():
            from .neyvia_browser import service_for
            service_for(workspace.bus.root).gate_address(args['url'])  # a Pay or Send link read in another tab
        return browsers(workspace).run('open', args['url'])
    if name == 'perception.browser.observe':
        sessions = getattr(workspace, '_perception_browser', None)
        if sessions is None or sessions.closed:
            return {'sessions': [], 'count': 0}
        sid = args.get('browserId')
        if sid is None:
            if len(sessions.sessions) != 1:
                raise ValueError('Observe exactly one owned private browser session before acting')
            sid = next(iter(sessions.sessions))
        return sessions.run('observe', sid)
    if name == 'perception.browser.action':
        from .eyes import browser_action
        from .browser_site_policy import acting_agent
        if acting_agent():
            from .browser_owner_steps import gate
            page = browsers(workspace).run('observe', args['browserId'])
            if page['revision'] == args['revision']:  # else the action itself answers that the page changed
                gate(workspace.bus.root, tab={'id': args['browserId'], 'url': page['url']}, args=args, owner=False, elements=page['elements'],
                     element=next((e for e in page['elements'] if e['id'] == args['element']), None))
        return browser_action(browsers(workspace), args)
    if name == 'perception.browser.close':
        return browsers(workspace).run('close_one', args['browserId'])
    raise ValueError('Unknown perception tool')
