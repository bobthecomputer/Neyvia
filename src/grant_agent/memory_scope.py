"""Canonical repo cue scope, with a one-time import from the owning host's old store."""
from __future__ import annotations

from dataclasses import replace
from functools import lru_cache
from pathlib import Path
import json
import sqlite3

from .state_recovery import database_address
from .task_memory import repo_identity, storage_directory, scoped_storage_root


@lru_cache(maxsize=128)
def repository_scope(path):
    try:
        return repo_identity(path)[1]
    except (OSError, ValueError):
        return None


def store_path(context):
    identity = repository_scope(str(context.place))
    if identity:
        return storage_directory() / ('cues-' + identity + '.sqlite3')
    if scoped_storage_root() is not None:
        return storage_directory() / 'cues-private.sqlite3'
    return context.root / '.agent_control/private_memory/store.sqlite3'


def _filed(db, owner, project, old, row):
    """(key, data) of a memory that comes into this project from another one, under a name that is still free there."""
    data = json.loads(row['data'])
    if db.execute("SELECT id FROM memories WHERE owner=? AND project=? AND key=? AND status IN ('active','pending') AND id<>?",
                  (owner, project, row['key'], row['id'])).fetchone():
        data['key'] = data['key'][:130] + ' [scope ' + old[:8] + ']'
    return data.get('key', row['key']).casefold(), json.dumps(data)


# Neyvia writes these itself and again when they change: beside a newer one an older one says nothing.
WRITTEN_AGAIN = ('project_map', 'learned_rules', 'project_brief')


def _said_twice(db, owner, project, row):
    """Whether the project already keeps this memory under the same name, in the same words or as a newer copy of its own."""
    kept = db.execute("SELECT data FROM memories WHERE owner=? AND project=? AND key=? AND status IN ('active','pending') AND id<>?",
                      (owner, project, row['key'], row['id'])).fetchone()
    if kept is None or row['status'] not in ('active', 'pending'):
        return False
    kept, data = json.loads(kept['data']), json.loads(row['data'])
    return kept.get('content') == data.get('content') or data.get('provenance', {}).get('kind') in WRITTEN_AGAIN


def _file_under(db, owner, scope, new, path):
    """Everything filed for one folder, with its history, under another one."""
    old = scope['project']
    db.execute('INSERT OR IGNORE INTO scopes(owner,project,path) VALUES(?,?,?)', (owner, new, path))
    offset = db.execute('SELECT generation FROM scopes WHERE owner=? AND project=?', (owner, new)).fetchone()[0]
    for row in db.execute('SELECT * FROM memories WHERE owner=? AND project=?', (owner, old)).fetchall():
        if _said_twice(db, owner, new, row):
            data = {**json.loads(row['data']), 'status': 'superseded'}
            db.execute("UPDATE memories SET project=?,status='superseded',data=? WHERE id=?", (new, json.dumps(data), row['id']))
            continue
        db.execute('UPDATE OR IGNORE memories SET project=?,key=?,data=? WHERE id=?', (new, *_filed(db, owner, new, old, row), row['id']))
    db.execute('UPDATE OR IGNORE requests SET project=? WHERE owner=? AND project=?', (new, owner, old))
    for table in ('events', 'sessions', 'revocations', 'refreshes'):
        db.execute(f'UPDATE OR IGNORE {table} SET project=?,generation=generation+? WHERE owner=? AND project=?', (new, offset, owner, old))
    db.execute('UPDATE OR IGNORE session_fences SET project=?,told=told+? WHERE owner=? AND project=?', (new, offset, owner, old))
    db.execute('UPDATE OR IGNORE given SET project=? WHERE owner=? AND project=?', (new, owner, old))
    db.execute('UPDATE scopes SET generation=? WHERE owner=? AND project=?', (offset + scope['generation'], owner, new))
    db.execute('DELETE FROM scopes WHERE owner=? AND project=?', (owner, old))  # empty now: everything is under the new path


@lru_cache(maxsize=16)
def _copied_from(root):
    from .service_handover import places, still_data
    return tuple(row['path'] for row in places(root)['before'] if row['for'] == 'data' and still_data(row['path']))


def place_of(root, folder):
    """The folder a chat's memory is filed under. For the place the data left, that is the data folder: a chat that began
    there and the person's memory outside any project stay one. The place of a copied data folder counts as long as
    Neyvia's data lies there; after that it is a folder like any other."""
    from .service_handover import _same_place, now_at
    place = now_at(root, folder)
    return root if any(_same_place(str(place), former) for former in _copied_from(str(root))) else place


def settle_data_folder(root):
    """Before the service opens anything: what belongs to this installation follows its data folder to its present path."""
    from . import learned_rules, project_brief, service_handover, task_memory
    service_handover.settle(root, learned_rules.follow_moved_data, project_brief.follow_moved_data)
    _copied_from.cache_clear()
    task_memory.follow_moved_data(root)


def _take_from(store, db, source, place_now, *, only=None):
    """Copy what the memory file ``source`` keeps for the data folder and the chats without a project into this one, with
    its history. The file stays as it is: the folder it belongs to may still be in use. Where both know a memory, the one
    changed last counts, so what was forgotten since stays forgotten. Returns the moves that file had followed itself.
    ``only``: this one project of the file, whose folder is the store's own now (folder_moves)."""
    from .cue_memory import PRIVATE_CHAT_FOLDER, _look_after
    context, owner = store.context, store.context.owner
    _look_after(context.root, source)
    there = sqlite3.connect(database_address(source), uri=True, timeout=5)
    try:
        there.row_factory = sqlite3.Row
        tables = {row[0] for row in there.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        if not {'scopes', 'memories'} <= tables:
            return set()  # it was damaged or cut off, and nothing in it can be read any more
        for scope in there.execute('SELECT * FROM scopes WHERE owner=?', (owner,)).fetchall():
            old = scope['project']
            if only not in (None, old):
                continue
            # In the file of one Git copy everything but its chats without a project is filed under that copy.
            place = context.root if source.name == 'cues-' + old + '.sqlite3' else place_now(scope['path'])
            target = context if only else replace(context, project_path=place) if place else None
            # A chat's own folder belongs to the data folder it lies in, also when it was not copied.
            if target is None:
                continue
            kept_in = replace(context, project_path=context.root) if PRIVATE_CHAT_FOLDER.search(str(place)) else target
            if not only and store_path(kept_in) != store.path:
                continue
            new = target.project
            db.execute('INSERT OR IGNORE INTO scopes(owner,project,path) VALUES(?,?,?)', (owner, new, str(target.place)))
            offset = db.execute('SELECT generation FROM scopes WHERE owner=? AND project=?', (owner, new)).fetchone()[0]
            for row in there.execute('SELECT * FROM memories WHERE owner=? AND project=?', (owner, old)):
                kept = db.execute('SELECT owner,project,revision FROM memories WHERE id=?', (row['id'],)).fetchone()
                if kept and (tuple(kept)[:2] != (owner, new) or kept['revision'] >= row['revision']):
                    continue
                key, data, status = *_filed(db, owner, new, old, row), row['status']
                if not kept and _said_twice(db, owner, new, row):
                    status, data = 'superseded', json.dumps({**json.loads(row['data']), 'status': 'superseded'})
                if kept:
                    db.execute('UPDATE OR IGNORE memories SET key=?,status=?,revision=?,data=? WHERE id=?', (key, status, row['revision'], data, row['id']))
                else:
                    db.execute('INSERT OR IGNORE INTO memories VALUES(?,?,?,?,?,?,?)', (row['id'], owner, new, key, status, row['revision'], data))
            # (table, the columns that count this file's generations: they go on behind the ones already here)
            for table, counted in (('requests', ()), ('events', ('generation',)), ('sessions', ('generation',)), ('revocations', ('generation',)),
                                   ('refreshes', ('generation',)), ('session_fences', ('told',)), ('given', ())):
                if table not in tables:
                    continue
                for row in there.execute(f'SELECT * FROM {table} WHERE owner=? AND project=?', (owner, old)):
                    values = {**dict(row), 'project': new, **{name: (row[name] or 0) + offset for name in counted}}
                    db.execute(f"INSERT OR IGNORE INTO {table}({','.join(values)}) VALUES({','.join('?' * len(values))})", list(values.values()))
            db.execute('UPDATE scopes SET generation=? WHERE owner=? AND project=?', (offset + scope['generation'], owner, new))
        return {row[0] for row in there.execute("SELECT source FROM scope_imports WHERE owner=? AND source LIKE 'left:%'", (owner,))
                } if 'scope_imports' in tables else set()
    finally:
        there.close()


def follow_moved_data(store, db):
    """Memories outside any project are filed under the path of Neyvia's own data folder, and the general preferences
    under the person's home folder. When the data left the program's folder, or the data folder itself was moved, copied or
    restored under another path (service_handover.settle), they belong to the new path: file them there, once.

    Only this account's own rows, and only in the data folder's own memory file: another installation has its own. A
    project's memories stay with it: they move only when the project lay in the data folder and came along.

    A copy of Neyvia made with Git keeps them in the person's home folder instead, in a file named after the copy's path
    (store_path). From there they are copied (_take_from), whichever way the earlier and the present copy were made."""
    from .service_handover import _same_place, moved_project, now_at, places
    from .task_memory import repository_at
    context = store.context
    folder = context.root / '.agent_control/private_memory/store.sqlite3'
    owner, holds_data = context.owner, store.path == store_path(replace(context, project_path=context.root))
    here = places(context.root) if store.path == folder or holds_data and scoped_storage_root() is None else {'data': '', 'general': '', 'before': []}
    before = here['before'] if here['data'] == str(context.root) else []
    db.execute('CREATE TABLE IF NOT EXISTS scope_imports(source TEXT,owner TEXT,project TEXT,PRIMARY KEY(source,owner,project))')
    # The other file of a Git copy, for projects without Git, follows too, but is not where the data folder's memories went.
    move = 'left:' if holds_data else 'elsewhere:'
    followed = {row[0] for row in db.execute("SELECT source FROM scope_imports WHERE owner=? AND source LIKE ?", (owner, move + '%'))}
    due = [row for row in before if move + row['left'] not in followed]

    def place_now(path):
        place = now_at(context.root, path)
        if str(place) != path:
            return place
        for row in due:
            if _same_place(path, row['path']):
                return context.root if row['for'] == 'data' else Path(here['general'])
        return next((place for row in before if row['for'] == 'data'
                     and (place := moved_project(context.root, row['path'], path))), None)

    for scope in db.execute('SELECT * FROM scopes WHERE owner=?', (owner,)).fetchall():
        place = place_now(scope['path'])
        if place is None:
            continue
        there = replace(context, project_path=place)
        if there.project != scope['project'] and store_path(there) == store.path:
            _file_under(db, owner, scope, there.project, str(there.place))
    if due and holds_data and scoped_storage_root() is None:
        # The latest place first, and none that it had followed itself: what is said there since then is that copy's own.
        earlier = [('left:' + row['left'], storage_directory() / ('cues-' + repository_at(row['path']) + '.sqlite3'))
                   for row in reversed(due) if row['for'] == 'data']
        taken = set()
        for left, source in [('', folder), *earlier]:
            if left not in taken and source != store.path and source.is_file():
                taken |= _take_from(store, db, source, place_now)
    db.executemany('INSERT INTO scope_imports VALUES(?,?,?)', [(move + row['left'], owner, row['path']) for row in due])
    # The folder this chat works in may be the earlier place itself, a project of its own by now.
    db.execute('INSERT OR IGNORE INTO scopes(owner,project,path) VALUES(?,?,?)', (*context.identity, str(context.place)))


def earlier_store(store):
    """The one store all projects shared in earlier versions, when there is one to take this project's memories from."""
    if scoped_storage_root() is not None:
        return None  # Isolated hosts seed explicit read-only copies, not host migration.
    legacy = store.context.root / '.agent_control/private_memory/store.sqlite3'
    return legacy if legacy != store.path and legacy.is_file() else None


def import_legacy(store, db):
    """Preserve claims and revocations; never search other hosts or read arbitrary files."""
    context, legacy = store.context, earlier_store(store)
    if legacy is None:
        return
    db.execute('CREATE TABLE IF NOT EXISTS scope_imports(source TEXT,owner TEXT,project TEXT,PRIMARY KEY(source,owner,project))')
    source = str(legacy.resolve())
    # An attached read-only database makes the import atomic with its checkpoint.
    db.execute('ATTACH DATABASE ? AS legacy', (database_address(legacy),))
    there = {row[0] for row in db.execute("SELECT name FROM legacy.sqlite_master WHERE type='table'")}
    if 'scopes' not in there:
        return  # it was damaged or cut off, and nothing in it can be read any more
    scopes = db.execute('SELECT * FROM legacy.scopes WHERE owner=?', (context.owner,)).fetchall()
    for scope in scopes:
        if db.execute('SELECT 1 FROM scope_imports WHERE source=? AND owner=? AND project=?',
                      (source, context.owner, scope['project'])).fetchone():
            continue
        if repository_scope(scope['path']) != repository_scope(str(context.place)):
            continue
        owner, old, new = context.owner, scope['project'], context.project
        db.execute('INSERT OR IGNORE INTO scopes VALUES(?,?,?,0)', (owner, new, str(context.place)))
        offset = db.execute('SELECT generation FROM scopes WHERE owner=? AND project=?', (owner, new)).fetchone()[0]
        for row in db.execute('SELECT * FROM legacy.memories WHERE owner=? AND project=?', (owner, old)).fetchall() if 'memories' in there else ():
            key, data = _filed(db, owner, new, old, row)
            db.execute('INSERT OR IGNORE INTO memories VALUES(?,?,?,?,?,?,?)',
                       (row['id'], owner, new, key, row['status'], row['revision'], data))
        if 'requests' in there:
            db.execute('INSERT OR IGNORE INTO requests SELECT owner,?,request,intent,id FROM legacy.requests WHERE owner=? AND project=?', (new, owner, old))
        if 'events' in there:
            db.execute('INSERT INTO events SELECT owner,?,generation+?,operation,id,revision,at,previous_hash FROM legacy.events WHERE owner=? AND project=?', (new, offset, owner, old))
        if 'sessions' in there:
            db.execute('INSERT OR IGNORE INTO sessions SELECT owner,?,session,generation+? FROM legacy.sessions WHERE owner=? AND project=?', (new, offset, owner, old))
        if 'revocations' in there:
            db.execute('INSERT INTO revocations SELECT owner,?,generation+? FROM legacy.revocations WHERE owner=? AND project=?', (new, offset, owner, old))
        if 'given' in there:
            db.execute('INSERT OR IGNORE INTO given SELECT owner,?,session,id,kind,revision FROM legacy.given WHERE owner=? AND project=?', (new, owner, old))
        db.execute('UPDATE scopes SET generation=? WHERE owner=? AND project=?', (offset + scope['generation'], owner, new))
        db.execute('INSERT INTO scope_imports VALUES(?,?,?)', (source, owner, old))
