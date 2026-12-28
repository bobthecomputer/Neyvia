"""Codex PostToolUse hook: tells Neyvia what Codex just edited or checked, and gives Codex the one line Neyvia may
have back (grant_agent/prove/turn.py): a line an earlier promise rests on, or a check that passes without the change.

It runs after every patch and shell command, so it ends before any slow import unless there is something to tell. It
never blocks a tool, and says nothing when Neyvia is closed. Codex itself reviews and trusts this hook. Chats Neyvia
started are already watched by Neyvia; they are skipped here.
"""
import json
import re
import sys

CHECK = re.compile(r'test|check|spec|lint|tsc|mypy|ruff|pyright|verify|proof|prove', re.I)


def lines(path, size):
    """The last ``size`` bytes of the transcript as rows, newest first."""
    with open(path, 'rb') as handle:
        handle.seek(0, 2)
        handle.seek(max(0, handle.tell() - size))
        return handle.read().split(b'\n')[::-1]


def runs_freely(event):
    """Codex runs this chat's commands without asking and without a sandbox: only then may Neyvia run its check again."""
    if event.get('permission_mode') != 'bypassPermissions':
        return False
    for line in lines(event['transcript_path'], 8_000_000):
        if b'"turn_context"' in line[:200]:
            policy = (json.loads(line).get('payload') or {}).get('sandbox_policy') or {}
            return (policy.get('type') if isinstance(policy, dict) else policy) == 'danger-full-access'
    return False


def main():
    event = json.loads(sys.stdin.buffer.read().decode('utf-8', 'replace'))  # sent as UTF-8; Windows would read its code page
    tool, given = str(event.get('tool_name') or ''), event.get('tool_input') or {}
    command = given.get('command') if isinstance(given, dict) else ''
    command = ' '.join(command) if isinstance(command, list) else str(command or '')
    if not event.get('transcript_path') or event.get('hook_event_name') != 'PostToolUse':
        return
    if tool == 'apply_patch' or command.lstrip().startswith('*** Begin Patch'):
        told = {'kind': 'edit', 'patch': command}
    elif CHECK.search(command):
        told = {'kind': 'ran', 'command': command, 'ok': True, 'mayRun': runs_freely(event)}  # no exit code here: Neyvia's first run finds out
    else:
        return
    with open(event['transcript_path'], encoding='utf-8') as handle:
        meta = json.loads(handle.readline()).get('payload') or {}
    if str(meta.get('originator') or '').startswith('neyvia'):
        return
    import hashlib
    import http.client
    import os
    from pathlib import Path
    from urllib.parse import urlsplit
    address = urlsplit(json.loads((Path(sys.argv[1]) / 'adapter.json').read_text())['backend'])
    if address.hostname not in {'127.0.0.1', 'localhost', '::1'}:
        return
    session = os.environ.get('NEYVIA_PACK_SESSION') or 'codex-' + hashlib.sha256(str(event['session_id']).encode()).hexdigest()[:32]
    link = http.client.HTTPConnection(address.hostname, address.port, timeout=3)
    link.request('POST', '/api/auth/local-session', b'{}', {'Content-Type': 'application/json'})
    signed = link.getresponse()
    cookie = str(signed.getheader('Set-Cookie') or '').split(';')[0]
    signed.read()
    link.request('POST', '/api/ui/harness-mods/session', json.dumps({'operation': 'prove', 'harness': 'codex', 'session': session, 'cwd': event['cwd'], **told}).encode(),
                 {'Content-Type': 'application/json', 'Cookie': cookie})
    answer = json.loads(link.getresponse().read())
    if answer.get('ok') is False:  # said on stderr below; 16 Dec: a broken answer here stayed unseen for an evening
        raise RuntimeError(answer.get('error') or 'no reason given')
    notes = (answer.get('data') or answer).get('notes') or []
    if notes:  # ASCII JSON, as in codex_hook.py
        print(json.dumps({'hookSpecificOutput': {'hookEventName': 'PostToolUse', 'additionalContext': '\n'.join(notes)}}, ensure_ascii=True))


if __name__ == '__main__':
    try:
        main()
    except Exception as exc:  # noqa: BLE001 - help for the agent, never a failed tool call
        print('Neyvia could not look at this change: ' + str(exc)[:200], file=sys.stderr)
    raise SystemExit(0)
