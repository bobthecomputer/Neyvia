"""Factor consecutive typed CL rows for a model, leaving the wire format alone."""

from __future__ import annotations

import json
import re

_COLUMNS = '[type ref parent field value]'
_HEADER = re.compile(r'S [\w-]+ h[0-9]+ #[0-9]+ ' + re.escape(_COLUMNS))
_ROW = re.compile(r'(E [\w-]+ [howei][0-9]+ (?:-|[howei][0-9]+) )(".*)')


def grouped_fields(text: str) -> str:
    """Bind (type, ref, parent) once per run of field/value pairs.

    The semantic codec quotes fields and emits a single scalar or ref per
    value. Keep those literal pairs, their order, and every row boundary with
    a different binding. The canonical one-field lines remain available in
    the raw tool response and history. No state persists across observations.
    """
    if _COLUMNS not in text:
        return text
    lines = text.split('\n')
    output = []
    header = previous = None
    for line in lines:
        if header is not None and (match := _ROW.fullmatch(line)):
            key, pair = match.groups()
            if key == previous:
                output[header] = output[header].replace(_COLUMNS, '[type ref parent (field value)+]')
                output[-1] += ' ' + pair
                continue
            previous = key
        else:
            previous = None
            header = len(output) if _HEADER.fullmatch(line) else None
        output.append(line)
    return '\n'.join(output)


# Only the files tool's known metadata fields can use the root abbreviation.
# In particular, a note body, a file preview, a proposal and a receipt stamp
# must survive byte for byte even if they happen to contain local paths.
_PATH_KEYS = ('path', 'parent', 'absolutePath')
_PATH_SLOT = re.compile(r'/(?:absolutePaths/\d+|entries/\d+/path|path|parent|place/path)\Z')
_ROOT = '$ROOT'


def _paths(value, shrink):
    if not isinstance(value, dict):
        return
    for field in _PATH_KEYS:
        if field in value:
            value[field] = shrink(value[field])
    if isinstance(value.get('absolutePaths'), list):
        value['absolutePaths'] = [shrink(item) for item in value['absolutePaths']]
    place = value.get('place')
    if isinstance(place, dict) and 'path' in place:
        place['path'] = shrink(place['path'])
    entries = value.get('entries')
    if isinstance(entries, list):
        for row in entries:
            if isinstance(row, dict) and 'path' in row:
                row['path'] = shrink(row['path'])


def _file_view(text, root):
    """Intern the exact, escaped workspace prefix only when it recurs."""
    if not root or ('S files ' not in text and 'D files ' not in text) or _ROOT in text:
        return text
    root = str(root)
    quoted = json.dumps(root, ensure_ascii=False)
    if len(root) < 12 or text.count(quoted[:-1]) < 3:
        return text
    count = 0

    def shrink(path):
        nonlocal count
        if isinstance(path, str) and (path == root or path.startswith((root + '\\', root + '/'))):
            count += 1
            return _ROOT + path[len(root):]
        return path

    lines = text.split('\n')
    files = False
    path_arrays = set()
    for i, line in enumerate(lines):
        if line.startswith('S '):
            files = line.startswith('S files ')
            path_arrays.clear()
            continue
        if not (line.startswith('D files ') or (files and line.startswith('E '))):
            files = False
            continue
        if line.startswith('E collection '):
            fields = line.split(' ', 5)
            if len(fields) == 6 and fields[4] == '"absolutePaths"':
                path_arrays.add(fields[2])
        if quoted[:-1] not in line:
            continue
        # The typed wire is still one scalar per row at this point.
        try:
            if line.startswith(('E {', 'D files [')):
                start = 2 if line.startswith('E ') else 8
                before = count
                data = json.loads(line[start:])
                if start == 2:
                    _paths(data, shrink)
                elif isinstance(data, list):
                    for op in data:
                        if isinstance(op, dict) and 'value' in op and _PATH_SLOT.fullmatch(str(op.get('path'))):
                            op['value'] = shrink(op['value'])
                if count != before:
                    lines[i] = line[:start] + json.dumps(data, ensure_ascii=False, separators=(',', ':'))
            else:
                row = line.split(' ', 5)
                if len(row) == 6 and (row[2] in path_arrays or row[4] in ('"path"', '"parent"', '"absolutePath"')):
                    before = count
                    short = shrink(json.loads(row[5]))
                    if count != before:
                        lines[i] = ' '.join(row[:5]) + ' ' + json.dumps(short, ensure_ascii=False)
        except (ValueError, RecursionError):
            return text
    if count < 3:
        return text
    view = 'M files path prefix for this result only: ' + _ROOT + '=' + quoted + '\n' + '\n'.join(lines)
    return view if len(view) < len(text) else text


def model_view(text, root=None):
    """Compact a CL result for model consumption. Never send this to the parser."""
    # Even a mixed batch may include part of an archived result. Never
    # rewrite its text or invalidate the source offsets for the next page.
    if 'HISTORY PAGE ' in text:
        return text
    return grouped_fields(_file_view(text, root))
