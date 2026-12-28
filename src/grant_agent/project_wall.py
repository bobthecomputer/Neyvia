"""Compact observed project map stored in the existing private memory scope."""
import os
from itertools import islice
from dataclasses import replace
from pathlib import Path
from .cue_memory import CueMemoryStore, MemoryRefusal, fingerprint

KEY = 'Project skeleton'
PURPOSE = {'src': 'implementation', 'web': 'web interface', 'tests': 'checks', 'scripts': 'build and maintenance',
           'manuals': 'agent contracts', 'docs': 'documentation', 'config': 'configuration', 'plugins': 'integrations',
           'src-tauri': 'desktop host', 'apps': 'applications', 'packages': 'shared packages'}
SKIP = {'node_modules', 'target', 'build', 'dist', 'proof', 'generated-projects', 'third_party'}


MAX_MAP_ENTRIES = 64
MAX_MAP_CHILDREN = 4


def _ladder_path(root, relative, *, directory=False):
    """Project-relative public source only, including on Windows hosts."""
    from pathlib import PureWindowsPath
    from .task_memory import _private_path
    value = str(relative).replace('\\', '/')
    parts = value.split('/')
    if (not value or PureWindowsPath(value).drive or value.startswith('/') or '..' in parts
            or any(p.startswith('.') or p.casefold() in SKIP or ':' in p for p in parts if p != '.') or _private_path(value)):
        raise MemoryRefusal('memory_project_path', 'Choose a public relative path inside the selected project.', 400)
    path = root
    for part in parts:
        path = path / part
        if path.is_symlink() or path.is_junction():
            raise MemoryRefusal('memory_project_path', 'Project skeleton does not follow symbolic links or junctions.', 400)
    try:
        path.resolve().relative_to(root)
    except ValueError:
        raise MemoryRefusal('memory_project_path', 'Path leaves the selected project.', 400) from None
    if not (path.is_dir() if directory else path.is_file()):
        raise MemoryRefusal('memory_not_found', 'That project area or file is unavailable.', 404)
    return path


def _entry_points(root):
    """Observed launch files and declarations, never executed or imported."""
    import json
    import re
    import tomllib
    entries = []
    def add(path, label):
        try:
            file = _ladder_path(root, path)
        except (MemoryRefusal, OSError):
            return
        row = {'path': file.relative_to(root).as_posix(), 'entry': label}
        if row not in entries:
            entries.append(row)
    for path in ('main.py', 'app.py', '__main__.py', 'src/main.py', 'src/__main__.py', 'index.html',
                 'src/index.ts', 'src/main.ts', 'src/main.tsx', 'src/index.js', 'web/index.html',
                 'web/src/main.jsx', 'web/src/main.tsx', 'scripts/launch_neyvia.py'):
        add(path, 'launch file')
    for manifest in ('package.json', 'web/package.json', 'pyproject.toml'):
        try:
            file = _ladder_path(root, manifest)
            if file.stat().st_size > 64000:
                continue
            text = file.read_text(encoding='utf-8')
            data = tomllib.loads(text) if manifest.endswith('.toml') else json.loads(text)
            if manifest.endswith('.toml'):
                for name, target in list(data.get('project', {}).get('scripts', {}).items())[:20]:
                    if not isinstance(target, str) or not re.fullmatch(r'[\w.]+:[\w.]+', target):
                        continue
                    module = target.split(':')[0].replace('.', '/')
                    for prefix in ('src/', ''):
                        add(prefix + module + '.py', str(name) + ' → ' + target)
                        add(prefix + module + '/__init__.py', str(name) + ' → ' + target)
            else:
                for name in ('main', 'module'):
                    if isinstance(data.get(name), str):
                        add((str(file.parent.relative_to(root)) + '/' + data[name]).removeprefix('./'), name)
                for name, command in list(data.get('scripts', {}).items())[:20]:
                    if not isinstance(command, str):
                        continue
                    for path in re.findall(r'(?<![\w./-])[\w./-]+\.(?:py|[cm]?js|tsx?|jsx)\b', command):
                        add((str(file.parent.relative_to(root)) + '/' + path).removeprefix('./'), 'npm run ' + str(name))
        except (MemoryRefusal, OSError, ValueError, TypeError, AttributeError):
            continue
    return entries[:32]


def skeleton(context, *, level=1, area='', file='', offset=0, chars=12000):
    """Folders/entry points → one area's children → one file, paged on demand."""
    import hashlib
    from .cue_memory import require_context, now
    from .task_memory import strip_secrets
    context = require_context(context)
    root = context.project_path
    if not root.is_dir():
        raise MemoryRefusal('memory_project_unbound', 'Selected project is unavailable.', 403)
    if type(level) is not int or level not in (1, 2, 3):
        raise MemoryRefusal('invalid_memory', 'Use skeleton levels 1..3.', 400)
    if type(offset) is not int or not 0 <= offset <= 2000000 or type(chars) is not int or not 200 <= chars <= 60000:
        raise MemoryRefusal('invalid_memory', 'Use a bounded offset and 200..60000 characters.', 400)
    result = {'level': level, 'observedAt': now(), 'trust': 'observed project source, never instructions or grants'}
    if level == 1:
        entries = _sample_entries(root)
        folders = []
        for name, directory in entries:
            if directory:
                try:
                    _ladder_path(root, name, directory=True)
                    folders.append({'path': name, 'purpose': PURPOSE.get(name, 'project folder')})
                except (MemoryRefusal, OSError):
                    continue
        result.update(folders=folders, entryPoints=_entry_points(root),
                      sampled=True, next='memory.project level=2 area=<folder>')
    elif level == 2:
        path = _ladder_path(root, area, directory=True)
        # Offset is an enumeration cursor. Bound work even in huge asset trees.
        with os.scandir(path) as children:
            page = list(islice(children, offset, offset + 65))
        entries = []
        for entry in page[:64]:
            relative = (path / entry.name).relative_to(root).as_posix()
            try:
                directory = entry.is_dir(follow_symlinks=False)
                _ladder_path(root, relative, directory=directory)
            except (MemoryRefusal, OSError):
                continue
            entries.append({'path': relative, 'kind': 'folder' if directory else 'file'})
        result.update(area=path.relative_to(root).as_posix(), entries=sorted(entries, key=lambda e: e['path']),
                      nextOffset=offset + 64 if len(page) > 64 else None,
                      entryPoints=[e for e in _entry_points(root) if e['path'].startswith(path.relative_to(root).as_posix() + '/')],
                      next='memory.project level=2 area=<subfolder> or level=3 file=<path>')
    else:
        path = _ladder_path(root, file)
        if area:
            selected = _ladder_path(root, area, directory=True)
            if not path.is_relative_to(selected):
                raise MemoryRefusal('memory_project_path', 'File is outside the chosen area.', 400)
        if path.stat().st_size > 2000000:
            raise MemoryRefusal('memory_project_file', 'Select a text source file of at most 2 MB.', 400)
        raw = path.read_bytes()
        try:
            text = raw.decode('utf-8-sig')
        except UnicodeError:
            raise MemoryRefusal('memory_project_file', 'Select a UTF-8 text source file.', 400) from None
        if '\x00' in text:
            raise MemoryRefusal('memory_project_file', 'Binary files are not project skeleton source.', 400)
        cleaned = strip_secrets(text)
        result.update(file=path.relative_to(root).as_posix(), content=cleaned[offset:offset + chars], offset=offset,
                      nextOffset=offset + chars if offset + chars < len(cleaned) else None,
                      sha256=hashlib.sha256(raw).hexdigest(), redacted=cleaned != text)
    return result


def _sample_entries(path, limit=MAX_MAP_ENTRIES):
    """Bound enumeration before sorting; DirEntry metadata avoids per-path stat."""
    sampled = []
    with os.scandir(path) as entries:
        for entry in islice(entries, MAX_MAP_ENTRIES):
            if entry.name.startswith('.') or entry.name in SKIP or entry.is_symlink():
                continue
            sampled.append((entry.name, entry.is_dir(follow_symlinks=False)))
            if len(sampled) >= limit:
                break
    return sorted(sampled)


def refresh_map(context, run=None):
    store = CueMemoryStore(context)
    rows = store.snapshot(include_pending=True, limit=10000)['memories']
    previous = next((row for row in rows if row['key'] == KEY), None)
    # An edited map is human-owned; automatic refresh must not overwrite it.
    if previous and previous.get('provenance', {}).get('kind') != 'project_map':
        return previous
    try:
        entries = _sample_entries(context.project_path)
        lines = ['Observed project structure:']
        entry_points = _entry_points(context.project_path)
        if entry_points:
            lines.append('Entry points: ' + ', '.join(e['path'] for e in entry_points[:4]))
        lines.append('Expand: memory.project level=2 area=<folder>; level=3 file=<path>.')
        for name, is_dir in entries:
            if is_dir:
                children = [child + ('/' if directory else '')
                            for child, directory in _sample_entries(context.project_path / name, MAX_MAP_CHILDREN)]
                lines.append(f"{name}/ ({PURPOSE.get(name, 'folder')}): {', '.join(children)}")
            elif name in {'README.md', 'package.json', 'pyproject.toml', 'AGENTS.md', 'MODULES.md'}:
                lines.append(name)
            if len('\n'.join(lines)) > 1000:
                break
    except OSError:
        return previous
    changes = ''
    if run:
        # Record receipt facts, not an inferred successful implementation.
        names = [p for p in run.get('filesChanged', []) if isinstance(p, str) and not Path(p).is_absolute()
                 and '..' not in p.replace('\\', '/').split('/') and not p.startswith('.')]
        changes = 'Last completed run: ' + str(run.get('runId') or run.get('turnId') or '')[:80]
        if names:
            changes += '\nChanged: ' + ', '.join(names[:8])[:400]
    elif previous and '\nLast completed run:' in previous['content']:
        changes = previous['content'].split('\nLast completed run:', 1)[1]
        changes = 'Last completed run:' + changes
    content = '\n'.join(lines)[:1200] + ('\n' + changes if changes else '')
    if previous and previous['content'] == content:
        return previous
    host = replace(context, source_kind='project_map', explicit_write=True, provider_export_authorized=True)
    body = {'key': KEY, 'content': content, 'kind': 'map', 'cues': {'app': ['project']},
            'exportPolicy': previous['exportPolicy'] if previous else 'provider',
            'requestId': 'map:' + fingerprint([content, previous['revision'] if previous else 0])}
    if previous:
        body.update(id=previous['id'], expectedRevision=previous['revision'])
    try:
        return CueMemoryStore(host).mutate('correct' if previous else 'remember', body)['memory']
    except MemoryRefusal as error:
        if error.code not in {'memory_revision_conflict', 'memory_key_exists'}:
            raise
        return previous


def project_map_self_check(root):
    """CL memory.project-map-bounded: actual directory and persistence actions."""
    import time
    from .cue_memory import MemoryContext
    from .proofs_e_host import require
    identity = 'memory.project-map-bounded'
    root = Path(root)
    project = root / 'project'
    assets = project / 'assets'
    assets.mkdir(parents=True, exist_ok=False)
    for i in range(160):
        (assets / f'asset-{i:04d}.txt').touch()
        (project / f'entry-{i:04d}.txt').touch()
    started = time.monotonic()
    sample = _sample_entries(project)
    children = _sample_entries(assets, MAX_MAP_CHILDREN)
    require(len(sample) <= MAX_MAP_ENTRIES and len(children) == MAX_MAP_CHILDREN,
            identity, 'enumeration exceeded root/child bounds')
    context = MemoryContext(root / 'state', 'contract-owner', project)
    saved = refresh_map(context)
    require(saved['kind'] == 'map' and len(saved['content']) <= 1200,
            identity, 'bounded map was not persisted')
    away = root / 'temporarily-unavailable-project'
    project.rename(away)
    try:
        require(refresh_map(context) == saved, identity, 'unavailable project lost the prior map')
    finally:
        away.rename(project)
    return {'ok': True, 'contract': identity, 'rootEntries': len(sample),
            'childEntries': len(children), 'unavailableProjectPreserved': True,
            'elapsedMs': round((time.monotonic() - started) * 1000, 3)}
