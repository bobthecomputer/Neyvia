"""Read only changed OpenCode parts for continuity, outside display projection.

The display reader rebuilds a whole session when it changes. Archival capture
instead pages by stable SQLite rowid and the saved update clock, retaining raw
part data alongside plain text. The source database is opened read-only.
"""
from __future__ import annotations

from contextlib import closing
import json
import sqlite3

from .connected_sessions.model import ContextUsage, Item, ItemsPage, SessionSummary
from .state_recovery import database_address


class OpenCodeHistoryReader:
    def __init__(self, adapter, session_id, cwd, state):
        from .connected_sessions.registry import parse_session_id
        parsed = parse_session_id(session_id)
        if not parsed or parsed[0] != 'opencode':
            raise ValueError('OpenCode history needs its own bound session')
        self.native_id, self.path = parsed[2], adapter._database(parsed[2])
        self.cwd = cwd
        self.incremental_updates = True
        self.through = state.get('throughSeq', -1) if state.get('seqKind') == 'opencode-rowid' else -1
        self.clock = state.get('updatedClock', 0) if self.through >= 0 else 0
        self.latest_clock = self.clock

    def read(self, session_id, *, before_seq=None, limit=200):
        where = 'm.session_id=?'
        args = [self.native_id]
        if before_seq is not None:
            where += ' AND p.rowid<?'
            args.append(before_seq)
        if self.through >= 0:
            where += """ AND (p.rowid>? OR p.time_updated>=? OR
                (json_extract(p.data,'$.type')='compaction' AND EXISTS(
                 SELECT 1 FROM message s WHERE s.session_id=m.session_id
                 AND json_extract(s.data,'$.parentID')=m.id
                 AND json_extract(s.data,'$.summary')=1 AND s.time_updated>=?)))"""
            args.extend([self.through, self.clock, self.clock])
        query = '''SELECT p.rowid,p.id,p.data,m.data,p.time_updated,
            (SELECT max(s.time_updated) FROM message s WHERE s.session_id=m.session_id
             AND json_extract(s.data,'$.parentID')=m.id AND json_extract(s.data,'$.summary')=1
             AND json_extract(s.data,'$.time.completed') IS NOT NULL AND json_extract(s.data,'$.error') IS NULL)
            FROM part p JOIN message m ON m.id=p.message_id WHERE ''' + where + ' ORDER BY p.rowid DESC LIMIT ?'
        with closing(sqlite3.connect(database_address(self.path.resolve()), uri=True, timeout=1)) as db:
            rows = db.execute(query, [*args, limit + 1]).fetchall()
        more, items = len(rows) > limit, []
        for seq, identity, raw, message, updated, compacted in reversed(rows[:limit]):
            part, metadata = json.loads(raw), json.loads(message)
            self.latest_clock = max(self.latest_clock, updated or 0, compacted or 0)
            kind, role = part.get('type'), metadata.get('role')
            data = {'rawPart': part, 'message': metadata}
            if kind == 'reasoning':
                kind = 'reasoning'  # capture_direct omits it
            elif kind == 'text' and role in {'user', 'assistant'}:
                kind = role
                data['text'] = str(part.get('text') or '')
            elif kind == 'tool':
                state = part.get('state') or {}
                inputs = state.get('input') or {}
                data.update(name=part.get('tool'), status={'completed': 'ok', 'error': 'error'}.get(state.get('status'), 'running'),
                            output=state.get('error') or state.get('output') or '', args=inputs,
                            files=[inputs['filePath']] if isinstance(inputs, dict) and inputs.get('filePath') else [])
            elif kind == 'compaction':
                data.update(state='completed' if compacted else 'started', trigger='auto' if part.get('auto') else 'manual')
            else:
                kind = 'notice'
            items.append(Item(session_id + '#' + identity, seq, kind, data=data))
        return ItemsPage(SessionSummary(session_id, 'opencode', 'Saved OpenCode history', cwd=str(self.cwd)),
                         items, ContextUsage(), has_earlier=more)
