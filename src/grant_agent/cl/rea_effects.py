"""CL effect family for neyvia.rea.*: inspections are reads that only add Evidence records; the three ledger writers are observed through the ledger itself."""
from .effects import _call

READS = {'neyvia.rea.inspect', 'neyvia.rea.binary', 'neyvia.rea.hashlink', 'neyvia.rea.strings', 'neyvia.rea.managed', 'neyvia.rea.managed_calls', 'neyvia.rea.javascript',
         'neyvia.rea.archive', 'neyvia.rea.sqlite', 'neyvia.rea.game', 'neyvia.rea.compare', 'neyvia.rea.upstream', 'neyvia.rea.providers', 'neyvia.rea.evidence',
         'neyvia.rea.unknowns', 'neyvia.rea.vuln_lookup', 'neyvia.rea.security_scan'}
SUPPORTED = {'neyvia.rea.evidence_export', 'neyvia.rea.unknown_record', 'neyvia.rea.unknown_update'}


def readonly(name, args):
    return True if name in READS else None


def snapshot_for(protocol, name, args):
    if name.endswith('.evidence_export'):
        from ..neyvia_game_mods import scoped
        from ..neyvia_rea import workspace_for
        try:
            exists = scoped(workspace_for(protocol.gateway.root), args['path']).exists()
        except (ValueError, KeyError, OSError):
            exists = None
        return {'outputExists': exists, 'records': _call(protocol, 'neyvia.rea.evidence', {'limit': 1}).get('count')}
    ledger = _call(protocol, 'neyvia.rea.unknowns', {'status': 'all', 'limit': 1000})
    return {'unknowns': {row['unknownId']: row for row in ledger.get('unknowns') or []}}


def checks_for(protocol, name, args):
    def verify(arguments, value, previous):
        if name.endswith('.evidence_export'):
            import hashlib
            from pathlib import Path
            if previous.get('outputExists') or not value.get('ok'):
                return False
            path = Path(value['path'])
            if not path.is_file() or path.stat().st_size != value.get('bytes'):
                return False
            return hashlib.sha256(path.read_bytes()).hexdigest() == value.get('sha256')
        fresh = _call(protocol, 'neyvia.rea.unknowns', {'status': 'all', 'limit': 1000})
        rows = {row['unknownId']: row for row in fresh.get('unknowns') or []}
        row = rows.get((value.get('unknown') or {}).get('unknownId'))
        if row is None:
            return False
        if name.endswith('.unknown_record'):
            return row['subject'] == arguments['subject'].strip() and row['question'] == arguments['question'].strip() and row['status'] in {'open', 'resolved', 'blocked'}
        before = previous['unknowns'].get(arguments['unknownId'])
        return before is not None and row['status'] == arguments['status'] and row['updatedAt'] is not None
    observer = 'neyvia.rea.evidence' if name.endswith('.evidence_export') else 'neyvia.rea.unknowns'
    return [{'name': 'rea-ledger-effect', 'observer': True, 'effect': True, 'deferred': False,
             'subjectKey': name + ':' + str(args.get('path') or args.get('unknownId') or args.get('question')),
             'subject': dict(args), 'observerTool': observer,
             'expectation': 'The exported bundle exists with the reported hash, or the unknowns ledger shows the recorded/updated row',
             'check': verify}]
