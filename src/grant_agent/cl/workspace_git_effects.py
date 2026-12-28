"""CL effect family for workspace.git.commit (plan 37 B19).

workspace.git.status is a read. A commit is observed by re-reading git after it, never through its answer alone:
HEAD moved to the answered commit, that commit's only parent is the HEAD from before (or it is the first commit),
its subject is the message's first line, and every tracked file that was changed before in the chat's folder is no
longer listed (in a larger repository, files outside that folder are left as they were).
"""
from __future__ import annotations

SUPPORTED = {'workspace.git.commit'}


def readonly(name, args):
    if name == 'workspace.git.status':
        return True
    if name == 'workspace.git.commit':
        return False
    return None


def _folder(protocol, args):
    from pathlib import Path
    root = Path(protocol.gateway.root).resolve()
    folder = (root / str(args.get('path') or '.')).resolve()
    folder.relative_to(root)
    return str(folder)


def snapshot_for(protocol, name, args):
    from ..workspace_git import read_status
    return read_status(_folder(protocol, args))


def checks_for(protocol, name, args):
    from ..workspace_git import in_scope, read_status, scope

    def verify(arguments, value, previous):
        if not isinstance(value, dict) or value.get('ok') is not True or not previous or not previous.get('repo'):
            return False
        fresh = read_status(_folder(protocol, arguments))
        last = fresh.get('lastCommit') or {}
        before_head = previous.get('head')
        inside = scope(protocol.gateway.root, previous['repo'])
        changed_before = {row['path'] for row in previous.get('changes', []) if row.get('tracked') and in_scope(row['path'], inside)}
        changed_before |= {str(p).replace('\\', '/') for p in arguments.get('paths') or []}
        still_changed = {row['path'] for row in fresh.get('changes', [])}
        return (fresh.get('repo') == previous['repo'] and bool(fresh.get('head')) and fresh['head'] != before_head
                and fresh['head'] == value.get('commit') == last.get('id')
                and last.get('parents') == ([before_head] if before_head else [])
                and last.get('subject') == str(arguments.get('message', '')).strip().splitlines()[0]
                and not (changed_before & still_changed))

    return [{'name': 'git-commit-effect', 'observer': True, 'effect': True, 'deferred': False,
             'subjectKey': 'git-repo:' + str(args.get('path') or '.'), 'subject': {'path': args.get('path') or '.'},
             'observerTool': 'workspace.git.status',
             'expectation': "A fresh git read shows HEAD on the new commit, whose parent is the old HEAD and whose subject is the message, and the committed files are no longer changed",
             'check': verify}]
