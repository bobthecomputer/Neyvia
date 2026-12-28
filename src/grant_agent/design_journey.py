"""The phone journey a builder declares in journey.json, read one way by the builder's look and the benchmark.

A journey is a JSON array of 2-18 steps. Actions: click (role/name, label or text), type (label or role/name, value,
optional replace to clear the field first), press (role/name or label, key), open (reload the entry page, or path to
open another page of the same site) and wait (exact visible text). The last step waits for the user-visible result.
Fields outside the format are dropped and listed (a builder who also wrote "type" or "url" is replayed on the fields
the format defines), and "type" stands in for a missing "action". A file problem is reported as a journey-file error,
never as a page error.
"""
from __future__ import annotations

import json
from pathlib import Path, PurePosixPath
import sys
from urllib.parse import quote, urljoin

ACTIONS = {'click', 'type', 'press', 'open', 'wait'}
FIELDS = {'action', 'role', 'name', 'text', 'label', 'value', 'key', 'path', 'replace'}
SCHEMA = ('click (role/name, label or text), type (label or role/name, value; replace true clears the field first), '
          'press (role/name or label, key), open (reload the entry page; path opens another page of the site) and '
          'wait (exact visible text)')


def _target(step) -> bool:
    return bool(step.get('role') and step.get('name')) or bool(step.get('label')) or bool(step.get('text'))


def read_steps(folder, ignored=None) -> list[dict]:
    """The declared steps, or ValueError naming the first problem and how to fix it. Dropped fields go to ignored."""
    folder = Path(folder)
    path = folder / 'journey.json'
    if not path.is_file():
        raise ValueError('journey.json is missing')
    try:
        steps = json.loads(path.read_bytes().decode('utf-8-sig'))
    except UnicodeDecodeError:
        raise ValueError('journey.json is not UTF-8 text') from None
    except json.JSONDecodeError as exc:
        raise ValueError(f'journey.json is not valid JSON: {exc}') from None
    if not isinstance(steps, list) or not 2 <= len(steps) <= 18 or not all(isinstance(s, dict) for s in steps):
        raise ValueError('journey.json must be a JSON array of 2 to 18 step objects')
    cleaned = []
    for number, step in enumerate(steps, 1):
        if 'action' not in step and step.get('type') in ACTIONS:
            step = {**{k: v for k, v in step.items() if k != 'type'}, 'action': step['type']}
        action = step.get('action')
        extra = sorted(set(step) - FIELDS)
        if action not in ACTIONS:
            raise ValueError(f'Step {number}: unknown action {action!r}. Use {SCHEMA}.')
        if extra and ignored is not None:
            ignored.append(f'Step {number}: {", ".join(extra)}')
        step = {k: v for k, v in step.items() if k in FIELDS}
        cleaned.append(step)
        if 'path' in step:
            relative = str(step['path'])
            parts = PurePosixPath(relative.replace(chr(92), '/'))
            if action != 'open' or parts.is_absolute() or '..' in parts.parts or ':' in relative or \
                    parts.suffix.lower() not in ('.html', '.htm') or not (folder / parts).is_file():
                raise ValueError(f'Step {number}: path must be on an open step and name an .html page of this site')
        if 'replace' in step and (action != 'type' or not isinstance(step['replace'], bool)):
            raise ValueError(f'Step {number}: replace is true or false on a type step')
        if action in ('click', 'press') and not _target(step):
            raise ValueError(f'Step {number}: {action} needs role and name, a label or visible text')
        if action == 'type' and (not (step.get('label') or (step.get('role') and step.get('name'))) or 'value' not in step):
            raise ValueError(f'Step {number}: type needs a label (or role and name) and a value')
        if action == 'press' and not step.get('key'):
            raise ValueError(f'Step {number}: press needs a key')
        if action == 'wait' and not step.get('text'):
            raise ValueError(f'Step {number}: wait needs the exact visible text')
    steps = cleaned
    if steps[-1].get('action') != 'wait':
        raise ValueError('The last step must wait for the user-visible result')
    if not any(step['action'] in ('type', 'click', 'press') for step in steps):
        raise ValueError('The journey needs at least one real click, type or press')
    return steps


def page_url(entry_url: str, relative: str) -> str:
    return urljoin(entry_url, quote(relative.replace(chr(92), '/')))


def replay(folder, entry_url: str, out) -> dict:
    """Replay journey.json at phone size with the human journey driver: the benchmark's flow record."""
    scripts = Path(__file__).resolve().parents[2] / 'scripts'
    if str(scripts) not in sys.path:
        sys.path.insert(0, str(scripts))
    from human_journey import run as drive
    ignored = []
    try:
        steps = read_steps(folder, ignored)
    except ValueError as exc:
        return dict(actions=[], errors=[], journeyError=str(exc), ignored=ignored, shots=[], expected=None, reached=False,
                    steps=[])
    journey = drive(dict(url=entry_url, steps=steps, viewport='phone', pageScheme='light'), out)
    rows = journey['steps']
    return dict(actions=[dict(action=row['action'], ok=row['ok'], **({'error': row['error']} if row.get('error') else {}))
                         for row in rows],
                errors=journey['errors'], journeyError=None, ignored=ignored,
                shots=[row['screenshot']['path'] for row in rows if 'screenshot' in row], expected=steps[-1]['text'],
                reached=bool(rows) and rows[-1]['index'] == len(steps) and all(row['ok'] for row in rows),
                steps=steps)
