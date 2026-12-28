"""Fresh, integrity-checked terminal completion; task effects still require G."""
from __future__ import annotations

import json
from pathlib import Path
import re

from ..action_receipts import _digest

SUPPORTED = {'terminal.exec'}


def _records(base):
    """The saved commands of this chat with their times, newest first. A chat can have any number of them."""
    rows = []
    for path in base.glob('*.json'):
        try:
            rows.append((path.lstat().st_mtime_ns, path))
        except OSError:
            continue
    return sorted(rows, reverse=True)


def snapshot_for(protocol, name, args):
    arguments = protocol.gateway.native.prepare_arguments(name, args)
    records = _records(protocol.gateway.actions.base)
    newest = records[:200]
    request_hash = _digest({'tool':name,'arguments':{'workspace':str(protocol.gateway.root),'arguments':arguments}})
    snapshot = {'existing': [path.name for _, path in newest], 'requestHash': request_hash,
                'since': newest[-1][0] if len(records) > len(newest) else 0}
    for _, path in newest:  # an earlier run of the same command, shown beside the new one; one that can't be read is passed over
        try:
            if path.is_symlink() or path.stat().st_size > 4*1024*1024:
                continue
            row = json.loads(path.read_bytes())
            if row.get('requestHash') != request_hash or row.get('toolId') != name or row.get('status') != 'completed':
                continue
            saved_path = path.with_suffix('.result')
            if saved_path.is_symlink() or saved_path.stat().st_size > 4*1024*1024:
                break
            saved = json.loads(saved_path.read_bytes())
        except (OSError, ValueError, AttributeError):
            continue
        if _digest(saved) == row.get('resultHash'):
            snapshot['execution'] = saved.get('toolResult', {})
        break
    return snapshot


def _observe(protocol, arguments, value, previous):
    base = protocol.gateway.actions.base.resolve()
    action_id = value.get('terminalActionId')
    paths = [protocol.gateway.actions._path(action_id)] if action_id else [
        path for changed, path in _records(base) if path.name not in previous['existing'] and changed >= previous.get('since', 0)]
    found = []
    for path in paths:
        if path.parent.resolve() != base or path.is_symlink() or path.stat().st_size > 4*1024*1024:
            raise ValueError('Terminal action record is outside its owning bound')
        row = json.loads(path.read_bytes())
        if row.get('toolId') != 'terminal.exec' or row.get('requestHash') != previous['requestHash']:
            continue
        if row.get('schema') != 'neyvia.native_action.v1' or row.get('status') != 'completed':
            return None
        result_path = path.with_suffix('.result')
        if result_path.is_symlink() or result_path.stat().st_size > 4*1024*1024:
            raise ValueError('Terminal saved result exceeds its owning bound')
        saved = json.loads(result_path.read_bytes())
        if _digest(saved) != row.get('resultHash') or saved.get('ok') is not True:
            return None
        command = saved.get('toolResult', {})
        if (command.get('command') != arguments['command'] or command.get('status') != 'completed'
                or command.get('exitCode') != 0 or command.get('timedOut') is not False
                or command.get('captureIncomplete') is not False):
            return None
        cwd = Path(arguments.get('cwd') or protocol.gateway.root)
        if not cwd.is_absolute():
            cwd = protocol.gateway.root/cwd
        if Path(command['cwd']).resolve() != cwd.resolve():
            return None
        if any(value.get(key) != command.get(key) for key in ('command','cwd','shell','exitCode','stdout','stderr','status')):
            return None
        found.append((row, command))
    if len(found) != 1:
        return None
    value['terminalActionId'] = found[0][0]['actionId']
    return found[0]


def checks_for(protocol, name, args):
    if name not in SUPPORTED:
        return []
    return [{'name':'effect-terminal-completion','observer':True,'effect':True,
             'subjectKey':'terminal:pending',
             'bindSubject':lambda arguments,value,previous:'terminal:'+value['terminalActionId'],
             'observerTool':'durable-terminal-action-store','subject':{'command':args['command']},
             'expectation':'Fresh exact command/cwd record and hash-checked saved output prove exit zero and complete capture; observer G proves the requested task effect',
             'check':lambda arguments,value,previous:_observe(protocol,arguments,value,previous) is not None}]


# 9 Nov: 9 of 14 live "Author observer-based G before the first mutation" refusals for terminal.exec were read-only
# probes (rg, Get-ChildItem, Select-String, git status, curl status codes). A command made only of these audited
# readers, with no redirection, no script invocation and no writing verb anywhere, is a read: it needs no G. Anything
# else stays a change. Full access is still required for terminal.exec either way (neyvia_gateway.FULL_ACCESS_ONLY).
_READERS = frozenset((
    'rg', 'grep', 'findstr', 'get-childitem', 'gci', 'ls', 'dir', 'get-content', 'gc', 'cat', 'type', 'select-string',
    'sls', 'select-object', 'select', 'where-object', 'where', '?', 'foreach-object', '%', 'sort-object', 'sort',
    'measure-object', 'measure', 'test-path', 'resolve-path', 'get-item', 'gi', 'get-itemproperty', 'split-path',
    'join-path', 'write-output', 'echo', 'write-host', 'format-table', 'ft', 'format-list', 'fl', 'out-string',
    'get-filehash', 'get-date', 'get-command', 'get-process', 'get-location', 'pwd', 'head', 'tail', 'wc', 'stat',
    'which', 'where.exe', 'group-object', 'compare-object', 'get-unique', 'convertfrom-json', 'convertto-json',
    'curl', 'curl.exe', 'git', 'hostname', 'whoami', 'tree'))
_GIT_READS = frozenset(('status', 'log', 'diff', 'show', 'rev-parse', 'ls-files', 'grep', 'blame', 'describe',
                        'shortlog', 'cat-file', 'ls-tree', 'merge-base', 'reflog', 'name-rev', 'rev-list'))
_WRITES = re.compile(
    r'(?i)(>|\b(set|new|remove|move|copy|rename|clear|add|export|invoke|start|stop|restart|install|uninstall|update|'
    r'register|unregister|enable|disable|push|mount|expand|compress|tee)-[a-z]+|\bout-(?!string\b)[a-z]+|'
    r'\bwrite-(?!output\b|host\b)[a-z]+|\biex\b|&\s*[$("' "'" r']|::\s*(write|create|delete|move|copy|append|open|replace)|'
    r'\.(delete|moveto|copyto|create|write\w*|append\w*|open\w*)\s*\(|--(output|outfile|upload-file|data\w*|form|request)\b|'
    r'\s-(o|t|f|d|x)(?=\s|$)|\b(rm|del|erase|rmdir|mkdir|md|mv|cp|touch|sc|ni|ri|mi|cpi)\b)')


def _segments(command):
    parts, current, quote = [], '', None
    index = 0
    while index < len(command):
        char = command[index]
        if quote:
            current += char
            if char == quote:
                quote = None
        elif char in '"\'':
            quote, current = char, current + char
        elif char in '|;' or command.startswith(('&&', '||'), index):
            parts.append(current)
            current = ''
            if command.startswith(('&&', '||'), index):
                index += 1
        else:
            current += char
        index += 1
    return [part.strip() for part in parts + [current] if part.strip()]


def readonly(name, args):
    """True for an audited read-only command; None leaves the default (a change that needs a G)."""
    if name != 'terminal.exec' or not isinstance(args, dict):
        return None
    command = str(args.get('command') or '').strip()
    if not command or len(command) > 4000 or '\n' in command or '`' in command:
        return None
    if command.lower().startswith('cmd /c '):
        command = command[7:].strip()
    unquoted = re.sub(r'"[^"]*"|\'[^\']*\'', '""', command)
    if _WRITES.search(unquoted) or '{' in unquoted and re.search(r'(?i)\b(foreach|for|while|if)\s*\(', unquoted):
        return None
    for segment in _segments(command):
        segment = re.sub(r'^\$[A-Za-z_]\w*\s*=\s*', '', segment)  # $p = <reader or literal>
        segment = segment.strip('() ')
        if not segment or re.fullmatch(r'"[^"]*"|\'[^\']*\'|\$?[\w.\[\]$]+|\(.*\)', segment):
            continue
        words = segment.split()
        head = words[0].lower().strip('(')
        if head not in _READERS:
            return None
        if head == 'git' and (len(words) < 2 or words[1].lower() not in _GIT_READS):
            return None
        if head in {'curl', 'curl.exe'} and re.search(r'(?i)\s-(o|O|T|F|d|X)\b|--(output|data|form|upload|request)', segment):
            return None
    return True
