"""Harness-neutral entrypoint: reviewed Neyvia tools plus session lifecycle aliases."""
from __future__ import annotations
import json
import os
from pathlib import Path
import runpy
import secrets
import sys
import time

CORE = runpy.run_path(str(Path(__file__).with_name('neyvia_mcp.py')))
BaseBackend, BaseServer = CORE['Backend'], CORE['Server']
HARNESS = os.environ.get('NEYVIA_HARNESS') or 'codex'
PACK = Path(__file__).resolve().parents[1]
PROPERTIES = {
    'context': {'query': {'type':'string'}},
    'inbox': {'after': {'type':'string'}},
    'report': {'state': {'type':'string','enum':['working','idle','error']}, 'answer': {'type':'string','maxLength':20000},
               # How the tools felt this turn (kept as felt, never proof): sent with the final idle report.
               'felt': {'type':'array','maxItems':8,'items':{'type':'object','properties':{
                   'tool':{'type':'string'},'kind':{'type':'string','enum':['confusing','slow','missing','misleading','good']},
                   'words':{'type':'string','maxLength':300},'better':{'type':'string','maxLength':300}},
                   'required':['kind','words'],'additionalProperties':False}},
               # Your own sub-agents right now: shown under this chat in Neyvia's Agents overview, with their finish times.
               'agents': {'type':'array','maxItems':20,'items':{'type':'object','properties':{
                   'name':{'type':'string','maxLength':80},'state':{'type':'string','enum':['working','waiting','done','failed','stopped']},
                   'step':{'type':'string','maxLength':200},'etaSeconds':{'type':'number','minimum':0},'waitingOn':{'type':'string','maxLength':200}},
                   'required':['name','state'],'additionalProperties':False}},
               'waitingOn': {'type':'string','maxLength':200}},
}


def _processes():
    """{pid: (parent pid, executable name)} for this PC, without psutil (Windows Toolhelp; /proc elsewhere).
    A Mac has no /proc: there the kernel is asked for this process and the ones above it, which is all codex_process needs."""
    table = {}
    if os.name == 'nt':
        import ctypes
        from ctypes import wintypes
        class Entry(ctypes.Structure):
            _fields_ = [('dwSize', wintypes.DWORD), ('cntUsage', wintypes.DWORD), ('th32ProcessID', wintypes.DWORD),
                        ('th32DefaultHeapID', ctypes.c_size_t), ('th32ModuleID', wintypes.DWORD), ('cntThreads', wintypes.DWORD),
                        ('th32ParentProcessID', wintypes.DWORD), ('pcPriClassBase', ctypes.c_long), ('dwFlags', wintypes.DWORD),
                        ('szExeFile', ctypes.c_wchar * 260)]
        kernel = ctypes.WinDLL('kernel32', use_last_error=True)
        kernel.CreateToolhelp32Snapshot.restype = wintypes.HANDLE
        snapshot = kernel.CreateToolhelp32Snapshot(2, 0)
        if not snapshot or snapshot == ctypes.c_void_p(-1).value:
            return table
        try:
            entry = Entry()
            entry.dwSize = ctypes.sizeof(Entry)
            ok = kernel.Process32FirstW(snapshot, ctypes.byref(entry))
            while ok:
                table[entry.th32ProcessID] = (entry.th32ParentProcessID, entry.szExeFile.casefold())
                ok = kernel.Process32NextW(snapshot, ctypes.byref(entry))
        finally:
            kernel.CloseHandle(snapshot)
        return table
    if sys.platform == 'darwin':
        import ctypes
        kernel, pid = ctypes.CDLL('/usr/lib/libproc.dylib'), os.getpid()
        while pid > 0 and pid not in table:
            row = ctypes.create_string_buffer(64)  # proc_bsdshortinfo: pid, parent pid, group, status, name (16 bytes), ...
            if kernel.proc_pidinfo(pid, 13, ctypes.c_uint64(0), row, 64) != 64:  # 13: PROC_PIDT_SHORTBSDINFO
                break
            parent = int.from_bytes(row.raw[4:8], sys.byteorder)
            table[pid] = (parent, row.raw[16:32].split(b'\0')[0].decode('utf-8', 'replace').casefold())
            pid = parent
        return table
    for stat in Path('/proc').glob('[0-9]*/stat'):
        try:
            text = stat.read_text()
            name = text[text.index('(') + 1:text.rindex(')')].casefold()
            table[int(stat.parent.name)] = (int(text[text.rindex(')') + 2:].split()[1]), name)
        except (OSError, ValueError, IndexError):
            continue
    return table


def codex_process():
    """The nearest ancestor that is a Codex process: the hook and the MCP server of one Codex thread share it."""
    table, pid = _processes(), os.getpid()
    for _ in range(8):
        parent = table.get(pid, (0, ''))[0]
        if not parent or parent not in table:
            return 0
        if table[parent][1].startswith('codex'):
            return parent
        pid = parent
    return 0


def _place(cwd):
    return os.path.normcase(os.path.abspath(cwd))


def remember(session, cwd, parent=None):
    """The hook registered this Codex thread: record it so this thread's MCP server reports into the same chat."""
    process = codex_process()
    if not process:
        return
    path = PACK / 'sessions' / f'{process}.json'
    try:
        rows = json.loads(path.read_text(encoding='utf-8'))
    except (OSError, ValueError):
        rows = {}
    rows[_place(cwd)] = {'session': session, 'parent': parent or {}, 'at': time.time()}
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(path.name + '.' + secrets.token_hex(4) + '.tmp')
    temporary.write_text(json.dumps(rows), encoding='utf-8')
    os.replace(temporary, path)


def adopted(cwd):
    """The session the hook registered for this Codex process and folder within the last day, else None."""
    process = codex_process()
    if not process:
        return None
    try:
        row = json.loads((PACK / 'sessions' / f'{process}.json').read_text(encoding='utf-8')).get(_place(cwd))
    except (OSError, ValueError, AttributeError):
        return None
    return row if row and time.time() - float(row.get('at') or 0) < 86400 else None


_OWN = 'pack-' + secrets.token_hex(16)


def harness_session():
    """The harness's own id for this conversation, when it hands one to its tool servers. Claude Code sets
    CLAUDE_CODE_SESSION_ID (and the desktop app CLAUDE_CODE_HOST_SESSION_ID) in the MCP server's environment; it stays
    the same when the server restarts (a reconnect, an app restart, a pack update). 8 Dec: the random per-process id
    gave a Claude Code chat a new, unreported Neyvia session after every restart, so pack_inbox lost the owner's
    messages and judge.quick answered 'This session has no Neyvia chat yet' right after the agent had reported."""
    names = {'claude-code': ('CLAUDE_CODE_SESSION_ID', 'CLAUDE_CODE_HOST_SESSION_ID')}.get(HARNESS, ())
    value = next((os.environ[name] for name in names if os.environ.get(name, '').strip()), '')
    return 'cc-' + __import__('hashlib').sha256(value.strip().encode()).hexdigest()[:32] if value else ''


def session():
    """One thread, one chat: an explicit NEYVIA_PACK_SESSION, else the hook's session for this thread, else the
    harness's own conversation id, else our own."""
    if os.environ.get('NEYVIA_PACK_SESSION'):
        return os.environ['NEYVIA_PACK_SESSION']
    row = adopted(os.getcwd()) if HARNESS == 'codex' else None
    return row['session'] if row else harness_session() or _OWN


def claude_session():
    """The Claude Code chat this server serves (Claude Code sets CLAUDE_CODE_SESSION_ID for its MCP servers): the work board
    holds this pack's claims as that chat, the id the Claude Code mod's edit guard claims with, so they never block each other."""
    value = os.environ.get('CLAUDE_CODE_SESSION_ID') if HARNESS == 'claude-code' else None
    return {'claudeSession': value} if value else {}


def lineage():
    """Who started this agent: a Neyvia chat's run or chat (inherited through its shell), and a helper id Neyvia gave it."""
    names = (('parentRun', 'NEYVIA_PARENT_RUN'), ('parentChat', 'NEYVIA_PARENT_CHAT'), ('helperId', 'NEYVIA_HELPER_ID'))
    return {key: os.environ[name] for key, name in names if os.environ.get(name)}


class Backend(BaseBackend):
    def request(self, path, body=None, timeout=90, headers=None):
        if (headers or {}).get('X-Neyvia-Agent-Binding'):
            # The chat's own grant (neyvia_mcp.agent_binding): the agent ingress answers as /api/ui/tools/call does.
            return super().request(path, body, timeout, headers)
        if HARNESS == 'claude-code' and os.environ.get('NEYVIA_RUN_ID'):
            # 11 Dec: Neyvia started this Claude Code chat. Its tool calls take the Claude Code mod route, which knows the
            # run's chat, so a published file lands on that chat's Outputs card. The outside-session route filed them
            # under a separate pack chat ("mod_...") that no one opens.
            return super().request(path, body, timeout, headers)
        if path == '/api/ui/claude-code/mod/catalog': path = '/api/ui/harness-mods/catalog'
        if path in {'/api/ui/claude-code/mod/tool', '/api/ui/tools/call'}:
            path = '/api/ui/harness-mods/tool'
            body = {**(body or {}), 'session':session(),'harness':HARNESS,'cwd':os.getcwd(),**lineage(),**claude_session()}
        answer = super().request(path,body,timeout)
        if isinstance(answer.get('data'),dict) and ('result' in answer['data'] or 'ok' in answer['data']):
            return answer['data']
        return answer


class Server(BaseServer):
    def core(self):
        rows = super().core()
        for operation, properties in PROPERTIES.items():
            rows.append({'name':'pack_' + operation, 'description':{
                'context':'Connect this outside session to Neyvia, read its CL primer, project memory and standing corrections.',
                'inbox':'Read owner messages from the linked Neyvia sidebar chat. Returns a cursor; acknowledge with after on the next call.',
                'report':'Report actual work and proof to the linked Neyvia sidebar chat. Does not claim checks passed or grant authority. '
                         'While working, add agents=[{name, state, step?, etaSeconds?, waitingOn?}] for your own sub-agents and waitingOn when you wait on the GPU, an approval, capacity or another chat. '
                         'On the final idle report add felt=[{tool, kind, words, better?}]: how the tools felt (confusing, slow, missing, misleading or good), kept as felt, never proof.',
            }[operation], 'inputSchema':{'type':'object','properties':properties,'required':['state','answer'] if operation == 'report' else [],'additionalProperties':False}})
        return rows

    def call(self, name, arguments):
        if name.startswith('pack_') and name[5:] in PROPERTIES:
            operation = name[5:]
            if os.environ.get('NEYVIA_RUN_ID'):
                # 11 Dec: Neyvia started this chat, so its context, memory, checks and reports already flow; a pack call here
                # opened a second "outside session" chat for the same work. Answer locally and keep the one chat.
                return CORE['text_result'](json.dumps({'ok':True,'neyviaChat':True,'note':'Neyvia started this chat: '
                    'context, memory, checks and reports are automatic here. No pack_' + operation + ' call is needed.'}),False)
            try:
                answer = self.backend.request('/api/ui/harness-mods/session', {'operation':operation,'session':session(),'harness':HARNESS,'cwd':os.getcwd(),**lineage(),**(arguments or {})})
                return CORE['text_result'](json.dumps(answer,ensure_ascii=False,default=str),answer.get('ok') is False)
            except (OSError,ValueError) as exc:
                return CORE['text_result']('Neyvia is not reachable: '+str(exc)[:200],True)
        return super().call(name,arguments)


def main():
    # NEYVIA_MCP=0 is reserved for Claude's verified native registration; this
    # adapter always offers its MCP catalog regardless of the parent environment.
    BaseServer.tools.__globals__['MOD_OWNS_TOOLS'] = False
    server=Server(Backend())
    try:
        for line in __import__('sys').stdin.buffer:
            if not line.strip(): continue
            try: message=json.loads(line)
            except ValueError: CORE['output']({'jsonrpc':'2.0','id':None,'error':{'code':-32700,'message':'Parse error'}});continue
            reply=CORE['dispatch'](server,message) if isinstance(message,dict) else None  # tools/call answers on its own thread
            if reply is not None: CORE['output'](reply)
    finally:
        # Do not invent an idle answer when the harness disconnects.
        pass
    return 0


if __name__ == '__main__': raise SystemExit(main())
