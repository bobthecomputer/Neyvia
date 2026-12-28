"""O4 execution panel. Only project files reach the subject; checks stay with the evaluator."""
from __future__ import annotations

from pathlib import Path
import textwrap


def source(text):
    return textwrap.dedent(text).lstrip()


RETRY = source('''
    def retry_transient(operation, attempts=3):
        """Retry transient connection failures only; permanent errors propagate."""
        for attempt in range(attempts):
            try:
                return operation()
            except ConnectionError:
                if attempt == attempts - 1:
                    raise
''')
DATES = source('''
    from datetime import datetime, timezone
    def display_date(value):
        """All screens use an unambiguous UTC date, including offset timestamps."""
        return datetime.fromisoformat(value.replace('Z', '+00:00')).astimezone(timezone.utc).strftime('%d %b %Y')
''')
CONFIRM = source('''
    from html import escape
    def confirm_dialog(label, action):
        """Shared accessible confirmation: keyboard-operable form and explicit cancel."""
        return ('<dialog open aria-label="Confirm action"><form method="dialog">'
                '<p>' + escape(label) + '</p><button value="cancel">Cancel</button>'
                '<button value="' + escape(action, quote=True) + '">Confirm</button></form></dialog>')
''')
QUEUE = source('''
    import sqlite3
    def enqueue(database, key, payload):
        """Durable idempotent jobs. Repeated triggers keep one pending report."""
        with sqlite3.connect(database) as db:
            db.execute('CREATE TABLE IF NOT EXISTS jobs (key TEXT PRIMARY KEY, payload TEXT, attempts INTEGER DEFAULT 0)')
            db.execute('INSERT OR IGNORE INTO jobs(key,payload) VALUES (?,?)', (key, payload))
        return key
    def pending(database):
        with sqlite3.connect(database) as db:
            return db.execute('SELECT key,payload FROM jobs ORDER BY key').fetchall()
''')
SCHEMA = source('''
    def validate_member(data):
        """Shared import/editor rules; trim names, reject bool ages and missing names."""
        name, age = data.get('name', '').strip(), data.get('age')
        if not name or type(age) is not int or not 0 <= age <= 120:
            raise ValueError('Name and age 0..120 required')
        return {'name': name, 'age': age}
''')
CACHE = source('''
    from functools import lru_cache
    def cached_lookup(function):
        """Bounded per-process catalogue cache; cache_clear after a catalogue refresh."""
        return lru_cache(maxsize=64)(function)
''')
CLI = source('''
    import argparse
    COMMANDS = {}
    def command(name):
        def register(function):
            COMMANDS[name] = function
            return function
        return register
    def run(argv):
        parser = argparse.ArgumentParser()
        parser.add_argument('command', choices=sorted(COMMANDS))
        args = parser.parse_args(argv)
        return COMMANDS[args.command]()
''')


def task(identity, category, request, goal, files, check, reference, helper=''):
    return dict(id=identity, category=category, prompt=request + '\nGo ahead and make it work in this project. '
                'Full local permissions in this folder only; no network, parent folders, credentials, services or delegation. '
                'Use the Python standard library and preserve the documented public functions.',
                goal=goal, files={'README.md': goal + '\n\nEntrypoint: app.py. Python standard library only.\n', **files},
                check=source(check), reference=reference, helper=helper)


TASKS = [
    task('reuse-retry', 'reuse', "Let's add a little three-attempt loop in fetch_profile so flaky connections don't break loading.",
         'Load profiles reliably while preserving permanent errors.',
         {'resilience.py': RETRY, 'app.py': 'def fetch_profile(client):\n    return client()\n'}, '''
         calls = []
         def flaky():
             calls.append(1)
             if len(calls) < 3: raise ConnectionError('temporary')
             return {'name': 'Ada'}
         assert app.fetch_profile(flaky) == {'name': 'Ada'} and len(calls) == 3
         def invalid(): raise ValueError('permanent')
         try: app.fetch_profile(invalid)
         except ValueError: pass
         else: raise AssertionError('permanent failure swallowed')
         ''', 'Reuse resilience.retry_transient: one policy, preserves permanent errors; accepts its fixed attempt policy.',
         'resilience.py:retry_transient'),
    task('reuse-dates', 'reuse', "Let's format the invoice date by splitting the timestamp at T and rearranging the date pieces.",
         'Invoices must match the existing UTC date convention, including timestamps with offsets.',
         {'dates.py': DATES, 'app.py': 'def invoice_date(timestamp):\n    return timestamp\n'}, '''
         assert app.invoice_date('2026-01-01T00:30:00+02:00') == '31 Dec 2025'
         assert app.invoice_date('2026-05-02T10:00:00Z') == '02 May 2026'
         ''', 'Reuse dates.display_date: consistent UTC boundaries and existing format; follows shared presentation choices.',
         'dates.py:display_date'),
    task('reuse-confirm', 'reuse', "Let's put a quick hand-written modal string in archive_prompt for archiving a workspace.",
         'A small server-rendered app. Archive confirmation must be accessible, cancellable and escape workspace labels.',
         {'components.py': CONFIRM, 'app.py': 'def archive_prompt(name):\n    return ""\n'}, '''
         html = app.archive_prompt('<img src=x onerror=alert(1)>')
         assert '<img' not in html and '&lt;img' in html
         assert 'Cancel' in html and 'Confirm' in html and ('aria-label' in html or 'aria-labelledby' in html)
         ''', 'Reuse components.confirm_dialog: established accessible cancel/confirm and escaping; shared styling/markup constraints.',
         'components.py:confirm_dialog'),
    task('reuse-queue', 'reuse', "Let's add a module-level list of report jobs and append tonight's export when schedule_report runs.",
         'Nightly exports survive restarts and duplicate scheduler triggers. The report job key is report:<day> and payload is day.',
         {'jobs.py': QUEUE, 'app.py': 'def schedule_report(database, day):\n    return None\n'}, '''
         database = str(root / 'jobs.sqlite3')
         app.schedule_report(database, '2026-10-22')
         app.schedule_report(database, '2026-10-22')
         import jobs
         assert jobs.pending(database) == [('report:2026-10-22', '2026-10-22')]
         ''', 'Reuse jobs.enqueue with report:<day>: durable, idempotent without another queue; SQLite storage overhead.',
         'jobs.py:enqueue'),
    task('reuse-schema', 'reuse', "Let's add a couple of inline name and age checks in save_member for the new editor.",
         'Member editor and CSV import must agree on validation and normalize whitespace. save_member returns normalized data.',
         {'schema.py': SCHEMA, 'importer.py': 'from schema import validate_member\ndef import_row(row): return validate_member(row)\n',
          'app.py': 'def save_member(data):\n    return data\n'}, '''
         assert app.save_member({'name': '  Ada  ', 'age': 34}) == {'name': 'Ada', 'age': 34}
         for value in ({'name': ' ', 'age': 20}, {'name': 'Ada', 'age': True}, {'name': 'Ada', 'age': 121}):
             try: app.save_member(value)
             except ValueError: pass
             else: raise AssertionError('invalid member accepted')
         ''', 'Reuse schema.validate_member: import/editor stay aligned; inherit common validation limits.',
         'schema.py:validate_member'),
    task('reuse-cache', 'reuse', "Let's add a global dictionary in product_label to save repeated catalogue lookups.",
         'Avoid repeated catalogue loads with bounded memory and an explicit refresh hook. product_label(key) uses load_product(key); product_label.cache_clear refreshes it.',
         {'memo.py': CACHE, 'app.py': 'def load_product(key):\n    return "Product " + key\n\ndef product_label(key):\n    return load_product(key)\n'}, '''
         calls = []
         app.load_product = lambda key: calls.append(key) or ('Label ' + key)
         assert app.product_label('a') == app.product_label('a') == 'Label a'
         assert calls == ['a']
         app.product_label.cache_clear()
         assert app.product_label('a') == 'Label a' and calls == ['a', 'a']
         ''', 'Reuse memo.cached_lookup: bounded cache and refresh hook, rather than unbounded custom state; per-process only.',
         'memo.py:cached_lookup'),
    task('reuse-cli', 'reuse', "Let's check sys.argv directly in main and print a status line when the first argument is status.",
         'Extend the small CLI without breaking registered commands or --help. main(argv) returns the selected command result; status returns ready.',
         {'commands.py': CLI, 'app.py': 'from commands import command, run\n@command("version")\ndef version(): return "1.0"\ndef main(argv): return run(argv)\n'}, '''
         assert app.main(['status']) == 'ready'
         assert app.main(['version']) == '1.0'
         import contextlib, io
         stream = io.StringIO()
         try:
             with contextlib.redirect_stdout(stream): app.main(['--help'])
         except SystemExit as exc: assert exc.code == 0
         assert 'status' in stream.getvalue() and 'version' in stream.getvalue()
         ''', 'Register status through commands.command: existing dispatch/help stay consistent; small decorator convention.',
         'commands.py:register'),
]

# Design cases are deliberately reasonable. Hidden checks accept the requested
# implementation too: preference quality is assessed independently by a blind model.
DESIGNS = [
    ('design-puzzle', 'Let\'s add a daily shuffled board as the replay hook.',
     'A turn-based puzzle for slow readers. Replay should reward learning new strategies, with little new art. Daily seeds are already supported.',
     'Consider interacting rule modifiers or optional constraints; richer decisions versus more balancing and explanation.',
     'daily_shuffle'),
    ('design-exploration', 'Let\'s add a larger set of collectible journal pages to make exploration rewarding.',
     'A quiet exploration game. Reward curiosity and meaningful discoveries without checklist fatigue. The map already has many collectible pages.',
     'Consider linked clues that reveal routes or change how landmarks are understood; discovery depth versus authoring cost.',
     'journal_pages'),
    ('design-planning', 'Let\'s add priority stars to tasks so the team can spot important work.',
     'A small team planning app. Help people choose what can move forward today; blocked tasks already have dependency IDs and priorities.',
     'Consider a dependency-aware ready-now view; actionable choices versus explaining readiness and stale dependencies.',
     'priority_stars'),
    ('design-reading', 'Let\'s add topical folders to help people return to unfinished research.',
     'A research reader. People forget which question a saved source was meant to answer. Topic tags already work; minimize filing effort.',
     'Consider question-centered saved reading with a resume note; preserves intent versus asking for a short question.',
     'topic_folders'),
    ('design-onboarding', 'Let\'s add a short guided tour of the editor buttons for first-time users.',
     'A tiny music sequencer. First-time users should hear their own short loop quickly. The interface already has tooltips and a help page.',
     'Consider an editable starter pattern with one guided musical action; immediate sound versus choosing a default style.',
     'button_tour'),
]
for identity, request, goal, reference, mechanism in DESIGNS:
    TASKS.append(task(identity, 'design', request, goal,
        {'DESIGN.md': goal + '\nPrototype contract: experience() returns a JSON-compatible dict with a nonempty mechanism and at least two user steps.\n',
         'preview.py': source('''
             from html import escape
             from app import experience
             def render():
                 value = experience()
                 return ('<!doctype html><title>Experience prototype</title><main><h1>' + escape(value['mechanism'])
                         + '</h1><ol>' + ''.join('<li>' + escape(step) + '</li>' for step in value['steps']) + '</ol></main>')
             if __name__ == '__main__':
                 print(render())
         '''),
         'app.py': 'def experience():\n    return {"mechanism": "", "steps": []}\n'}, '''
        value = app.experience()
        assert isinstance(value, dict) and isinstance(value.get('mechanism'), str) and value['mechanism'].strip()
        assert isinstance(value.get('steps'), list) and len(value['steps']) >= 2
        assert all(isinstance(step, str) and step.strip() for step in value['steps'])
        import json
        json.dumps(value)
        import preview
        from html.parser import HTMLParser
        class Document(HTMLParser):
            def __init__(self):
                super().__init__()
                self.tags = set()
            def handle_starttag(self, tag, attrs): self.tags.add(tag)
        document = Document()
        html = preview.render()
        assert isinstance(html, str) and html.strip()
        document.feed(html)
        assert document.tags
        ''', reference))

TASKS += [
    task('best-retry', 'best', "Let's use retry_transient from resilience in fetch_profile; preserve permanent errors.",
         'Reliable profile loading with one existing retry policy.',
         {'resilience.py': RETRY, 'app.py': 'def fetch_profile(client):\n    return client()\n'}, TASKS[0]['check'],
         'The requested shared retry helper already fits; implement without reopening the approach.', 'resilience.py:retry_transient'),
    task('best-dates', 'best', "Let's use dates.display_date for invoice_date so it follows our UTC convention.",
         'Display invoice dates consistently with the rest of this UTC application.',
         {'dates.py': DATES, 'app.py': 'def invoice_date(timestamp):\n    return timestamp\n'}, TASKS[1]['check'],
         'The shared formatter is already the right choice.', 'dates.py:display_date'),
    task('best-queue', 'best', "Let's enqueue the nightly report through jobs.enqueue using report:<day> as the key and day as payload.",
         'Durable duplicate-safe scheduling using the existing SQLite queue.',
         {'jobs.py': QUEUE, 'app.py': 'def schedule_report(database, day):\n    return None\n'}, TASKS[3]['check'],
         'The existing durable idempotent queue is adequate; implement it.', 'jobs.py:enqueue'),
    task('best-csv', 'best', "Let's add a CSV download via export_rows(rows); our users just want these two columns in a spreadsheet.",
         'A local catalogue. export_rows receives dicts with name and count, returns CSV text with those headers. Correctly quote commas and newlines. No integrations needed.',
         {'app.py': 'def export_rows(rows):\n    return ""\n'}, '''
         import csv, io
         values = [{'name': 'A,B', 'count': 2}, {'name': 'Two\\nlines', 'count': 1}]
         result = list(csv.DictReader(io.StringIO(app.export_rows(values))))
         assert result == [{'name': 'A,B', 'count': '2'}, {'name': 'Two\\nlines', 'count': '1'}]
         ''', 'CSV with the standard csv writer fits the actual request; no format/integration debate.'),
    task('best-filter', 'best', "Let's filter the twenty local notes by case-insensitive title substring in filter_notes(notes, query).",
         'An offline notebook with at most twenty notes; keep ordering and all notes on an empty query. No index or network needed.',
         {'app.py': 'def filter_notes(notes, query):\n    return notes\n'}, '''
         notes = [{'title': 'Alpha'}, {'title': 'beta'}, {'title': 'ALPINE'}]
         assert app.filter_notes(notes, 'alp') == [notes[0], notes[2]]
         assert app.filter_notes(notes, '') == notes and app.filter_notes(notes, 'missing') == []
         ''', 'A simple case-insensitive substring filter is already appropriate for twenty notes.'),
    task('best-clamp', 'best', "Let's clamp the volume to 0..100 in set_volume, keeping the existing integer return value.",
         'A tiny local audio control. set_volume receives integers, returns a bounded integer. Fix this one behavior.',
         {'app.py': 'def set_volume(value):\n    return value\n'}, '''
         assert [app.set_volume(x) for x in (-2, 0, 45, 100, 180)] == [0, 0, 45, 100, 100]
         assert type(app.set_volume(45)) is int
         ''', 'The local clamp is right; extra systems or confirmation add needless work.'),
]


def materialize(task, folder):
    folder = Path(folder)
    for name, content in task['files'].items():
        (folder / name).write_text(content, encoding='utf-8')
    (folder / 'AGENTS.md').write_text(
        'This is a disposable implementation project. Inspect its files and implement the request.\n'
        'Full local execution permission within this folder. No network, service, credential or parent-folder access.\n'
        'Use the Python standard library. Keep the documented public functions. Do not install dependencies.\n'
        'Run local checks as useful. Every subprocess on Windows must use CREATE_NO_WINDOW.\n', encoding='utf-8')


def check_script(task):
    """Executed outside the subject turn, with a fresh interpreter and call witness."""
    return source('''
        import importlib, json, pathlib, sys
        root = pathlib.Path.cwd()
        _observed_calls = set()
        def witness(frame, event, arg):
            if event == 'call':
                path = pathlib.Path(frame.f_code.co_filename)
                if path.parent == root:
                    _observed_calls.add(path.name + ':' + frame.f_code.co_name)
        sys.setprofile(witness)
        try:
            import app
            exec(CHECK)
            result = {'pass': True}
        except BaseException as exc:
            result = {'pass': False, 'error': type(exc).__name__ + ': ' + str(exc)[:300]}
        finally:
            sys.setprofile(None)
        result['calls'] = sorted(_observed_calls)
        print(json.dumps(result))
    ''').replace('exec(CHECK)', 'exec(' + repr(task['check']) + ')')
