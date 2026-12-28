"""Executable CL contracts for pack coverage, reversibility and outside sessions."""
from __future__ import annotations
from copy import deepcopy
import hashlib
import json
from pathlib import Path
import tempfile
from types import SimpleNamespace

from .proofs_helpers import CONTRACTS as HELPER_CONTRACTS, observations as helper_observations

CONTRACTS = ['mods.harness.coverage','mods.install.reversible','mods.session.linked',*HELPER_CONTRACTS,'mods.release.parity']


def require(condition, reason):
    if not condition: raise ValueError('harness-mods: '+reason)


def coverage(root):
    from . import harness_mods as mods
    from .native_tools import NativeToolRegistry
    registry=NativeToolRegistry(root)
    names={row['name'] for row in registry.list_tools(include_schemas=True)}
    from .neyvia_manuals import get_manual, validate
    validate(get_manual('harness-mods')[2],registry)
    ledgers={identity:mods.parity(identity) for identity in mods.specs()}
    def audit(data):
        failures=[]
        for identity, ledger in data.items():
            if set(ledger['tools']) != names: failures.append(identity+': registry differs')
            for name,row in ledger['tools'].items():
                if row.get('status')=='routed' and not row.get('route'): failures.append(name+': no route')
                elif row.get('status')=='natively_excluded' and not row.get('reason'): failures.append(name+': no reason')
                elif row.get('status')=='unavailable' and not row.get('missingPrerequisite'): failures.append(name+': no prerequisite')
                elif row.get('status') not in {'routed','natively_excluded','unavailable'}: failures.append(name+': invalid disposition')
        return failures
    require(not audit(ledgers),str(audit(ledgers)))
    broken=deepcopy(ledgers);broken['codex']['tools'].pop('neyvia.memory.recall')
    require(bool(audit(broken)),'a dropped memory route passed')
    # The block is copied into every user's CLAUDE.md/AGENTS.md: it speaks of 'the person', never one owner's name (N38).
    import re
    named=[identity for identity in ledgers if re.search(r'Paul',mods.instructions(identity))]
    require(not named,'shipped instructions name the PC owner: '+', '.join(named))
    require(mods.build(check=True)['ok'],'generated skills or instructions are stale')
    return {'harnesses':len(ledgers),'registeredTools':len(names),'missingRouteRejected':True,'generated':True}


def reversible(root):
    from . import harness_mods as mods
    home,project=root/'home',root/'project';home.mkdir(parents=True);project.mkdir()
    agents=project/'AGENTS.md';agents.write_bytes(b'# Project rules\r\nKeep this exact text.\r\n')
    config=home/'.config/opencode/opencode.json';config.parent.mkdir(parents=True)
    config.write_bytes(b'{\r\n  // Keep the owner comment\r\n  "mcp": {"other": {"type":"local", "command":["other"]}},\r\n  "theme": "custom"\r\n}\r\n')
    codex_hooks=home/'.codex/hooks.json';codex_hooks.parent.mkdir(parents=True)
    codex_hooks.write_text(json.dumps({'hooks':{'UserPromptSubmit':[{'hooks':[{'type':'command','command':'owner-hook'}]}]}}))
    observations=[]
    for identity in mods.specs():
        first=mods.install(identity,home=home,project=project)
        again=mods.install(identity,home=home,project=project)
        require(not again.get('changedFiles'),identity+': repeated install wrote files')
        surface=mods.adapter(identity)
        if surface.get('config'):
            target=project if surface.get('project') else home
            content=(target/surface['config']).read_bytes().decode()
            value=mods.config_value(content,surface['kind'],surface['key'])
            require(value!=mods.ABSENT,identity+': no MCP configuration')
            if identity=='opencode': require(value['type']=='local' and isinstance(value['command'],list),'OpenCode shape')
            else: require(isinstance(value['args'],list) and isinstance(value['env'],dict),identity+': stdio shape')
        observations.append({'harness':identity,'files':len(first['files']),'repeatUnchanged':True,'transport':mods.capabilities(identity)['transport']})
    second = root / 'second-project';second.mkdir()
    for identity in ('hermes','kimi-code','gptme','cursor'):
        first = mods.install(identity,home=home,project=second)
        again = mods.install(identity,home=home,project=second)
        require(not again.get('changedFiles'),identity+': second project is not idempotent')
        mods.remove(identity,home=home,project=second)
        surface=mods.adapter(identity)
        config_path=home/surface['config']
        require(mods.config_value(config_path.read_text(),surface['kind'],surface['key'])!=mods.ABSENT,identity+': another project lost its shared connection')
    # A saved install created on an older build is refreshed through the real
    # update entrypoint without requiring any download or another owner click.
    # The older build carried three pages this one dropped: one untouched, one the person edited, one with their notes
    # beside it. A page of their own and an edited page this build still carries stay theirs too.
    index=home/'.neyvia/mods/installed.json';data=json.loads(index.read_text())
    pages=home/'.agents/skills'
    def page(name,text,listed=True):
        path=pages/name/'SKILL.md';path.parent.mkdir(exist_ok=True);path.write_bytes(text)
        if listed:
            for key,record in data.items():
                receipt_path=home/'.neyvia/mods'/(key+'.json');receipt=json.loads(receipt_path.read_text())
                if not any(row['path'].startswith(str(pages)) for row in receipt['entries']): continue
                receipt['entries'].append({'path':str(path),'mode':'file','hash':mods.digest(text)});record['files'].append(str(path))
                receipt_path.write_text(json.dumps(receipt))
        return path
    dropped=page('neyvia-old-manual',b'old');rewritten=page('neyvia-old-edited',b'old');noted=page('neyvia-old-noted',b'old')
    own=page('neyvia-my-own',b'mine',listed=False)
    rewritten.write_bytes(b'old, my words');(noted.parent/'notes.txt').write_bytes(b'my notes')
    carried=pages/'neyvia-look/SKILL.md';shipped=carried.read_bytes();carried.write_bytes(shipped+b'my line')
    for record in data.values(): record['sourceDigest']='previous-build'
    index.write_text(json.dumps(data))
    # A try or a check beside the running Neyvia listens on another port: it leaves these packs to the service they name.
    require(mods.update_installed(home,port=9)['updates']==[],'a second service rewrote the packs of the running one')
    (pages/'neyvia-long-gone').mkdir()
    updated=mods.update_installed(home,port=47881)
    require(updated['ok'] and any(row['harness']=='codex' for row in updated['updates']),'installed pack did not update')
    require(not (pages/'neyvia-long-gone').exists(),'an update left an empty folder of an older build')
    require(not dropped.parent.exists() and not noted.exists(),'an update left a page this build no longer carries')
    require(own.read_bytes()==b'mine' and rewritten.read_bytes()==b'old, my words' and (noted.parent/'notes.txt').is_file()
            and carried.read_bytes()==shipped+b'my line','an update removed or overwrote what the person added')
    kept=[path for row in updated['updates'] for path in row.get('kept') or []]
    require(str(rewritten) in kept and str(carried) in kept,'an update does not say which pages it left to the person')
    # A page placed by hand with the pack's own words is adopted, so the next update reaches it: the first prompt improver
    # was copied into Codex by hand and would have stayed at its old text for good (17 Dec).
    copied=pages/'neyvia-plan/SKILL.md'
    for key in data:
        receipt_path=home/'.neyvia/mods'/(key+'.json');receipt=json.loads(receipt_path.read_text())
        receipt['entries']=[row for row in receipt['entries'] if row['path']!=str(copied)];receipt_path.write_text(json.dumps(receipt))
    adopted=mods.install('codex',home=home)
    require(str(copied) in adopted['files'] and str(copied) not in (adopted.get('kept') or []),'a page that already says what the pack says was left out of later updates')
    for path in (own,rewritten,noted.parent/'notes.txt',carried):
        path.unlink();
    for folder in (own.parent,rewritten.parent,noted.parent): folder.rmdir()
    for identity in mods.specs(): mods.install(identity,home=home,project=project)
    # Refuse a genuine edit without partially changing any files.
    owned=home/'.agents/skills/neyvia/SKILL.md';owned.write_bytes(owned.read_bytes()+b'\nOwner addition\n')
    # The lock file is bookkeeping (on Windows every lock appends a byte to it), not a pack file.
    snapshot=lambda:{str(p):mods.digest(p.read_bytes()) for base in (home,project) for p in base.rglob('*') if p.is_file() and p.name!='.lock'}
    before=snapshot()
    try: mods.remove('codex',home=home)
    except ValueError: pass
    else: raise ValueError('an edited skill was deleted')
    require(before==snapshot(),'failed remove partially changed files')
    owned.write_bytes(owned.read_bytes().removesuffix(b'\nOwner addition\n'))
    for identity in reversed(mods.specs()):
        mods.remove(identity,home=home,project=project)
        require(mods.remove(identity,home=home,project=project)['ok'],identity+': repeated remove failed')
    require(json.loads(codex_hooks.read_text())['hooks']['UserPromptSubmit']==[{'hooks':[{'type':'command','command':'owner-hook'}]}],'owner Codex hook was lost')
    require(agents.read_bytes()==b'# Project rules\r\nKeep this exact text.\r\n','instructions or CRLF lost')
    text=config.read_bytes().decode()
    require('// Keep the owner comment' in text and '"theme": "custom"' in text,'JSONC comment or unrelated field lost')
    require(mods.config_value(text,'json',['mcp','other'])=={'type':'local','command':['other']},'peer MCP server lost')
    require(mods.config_value(text,'json',['mcp','neyvia'])==mods.ABSENT,'owned MCP server not removed')
    # A new process can recover a journal interrupted after its file write.
    target=home/'interrupted.txt';target.write_bytes(b'after')
    journal=home/'.neyvia/mods/transaction.json'
    journal.write_text(json.dumps([{'path':str(target),'before':__import__('base64').b64encode(b'before').decode(),'afterHash':mods.digest(b'after')}]))
    mods.recover(home);require(target.read_bytes()==b'before','journal recovery lost original bytes')
    # The next pack write undoes an interrupted one by itself (17 and 18 Nov: a service restart killed the startup
    # refresh mid-write, and every pack update was refused until someone ran recover by hand).
    b64=__import__('base64').b64encode
    target.write_bytes(b'after');stale=home/'.neyvia/mods/.neyvia-half';stale.write_bytes(b'')
    journal.write_text(json.dumps([{'path':str(target),'before':b64(b'before').decode(),'afterHash':mods.digest(b'after')}]))
    fresh=home/'next-write.txt'
    with mods.locked(home) as root: mods._commit({fresh:(None,b'next')},root)
    require(target.read_bytes()==b'before' and fresh.read_bytes()==b'next','the next write did not undo the interrupted one')
    require(not journal.exists() and not stale.exists(),'interrupted journal or half-written file left behind')
    # A file edited by hand after the interruption keeps the edit, and no longer stops the next write.
    target.write_bytes(b'hand edit')
    journal.write_text(json.dumps([{'path':str(target),'before':b64(b'before').decode(),'afterHash':mods.digest(b'after')}]))
    with mods.locked(home) as root: mods._commit({fresh:(b'next',b'again')},root)
    require(target.read_bytes()==b'hand edit','a hand-edited file was overwritten by recovery')
    require(fresh.read_bytes()==b'again' and not journal.exists(),'a hand-edited file still blocks every other pack')
    return {'harnesses':observations,'editedFileRefused':True,'unrelatedSettingsPreserved':True,'update':True,'recovery':True}


def linked(root):
    from .harness_mod_sessions import request
    from .neyvia_conversations import NeyviaConversationStore
    from .connected_sessions.neyvia import NeyviaAdapter
    from .connected_sessions.model import TurnOptions
    root.mkdir(parents=True,exist_ok=True)
    backend=SimpleNamespace(root=root,username='proof',conversation_store=NeyviaConversationStore(root))
    # The adapter's availability probe only needs an actual dispatch method;
    # this one must never be used to launch a model for an outside chat.
    def forbidden(*args,**kwargs): raise ValueError('outside steer attempted a model dispatch')
    backend.dispatch=forbidden
    backend.neyvia_mcp=SimpleNamespace(conversations=backend.conversation_store)
    body={'harness':'codex','session':'contract-outside','cwd':str(root),'operation':'report','state':'working','answer':'Checking the installed pack'}
    first=request(backend,body,user='proof');sid=first['sessionId']
    adapter=NeyviaAdapter(backend)
    summary=adapter.session_summary(sid)
    require(summary.id == sid,'report link is not the canonical sidebar session id')
    require(summary.status=='working' and not summary.capabilities.stop and not summary.capabilities.model_choice,'outside sidebar controls misrepresent ownership')
    events=[]
    adapter.start_turn(sid,'<neyvia-memory>Host recall data</neyvia-memory>\n\nCheck install and remove too.',TurnOptions(),cwd=str(root),run_id='proof-inbox',emit=events.append)
    inbox=request(backend,{**body,'operation':'inbox'},user='proof')
    require([m['text'] for m in inbox['messages']]==['Check install and remove too.'],'sidebar reply not delivered')
    require(not request(backend,{**body,'operation':'inbox','after':inbox['next']},user='proof')['messages'],'ack cursor replayed inbox')
    require(request(backend,{**body,'operation':'inbox'},user='proof')['messages']==inbox['messages'],'unacknowledged messages lost')
    try: request(backend,{**body,'operation':'inbox','after':'another-session'},user='proof')
    except ValueError: pass
    else: raise ValueError('cross-session inbox cursor accepted')
    elsewhere=root/'elsewhere';elsewhere.mkdir()
    try: request(backend,{**body,'cwd':str(elsewhere)},user='proof')
    except ValueError: pass
    else: raise ValueError('session project binding changed')
    # What an outside session reads, edits and runs reaches its change watch, before and after it has a chat (16 Dec: every
    # such call failed on a name, and so did every closing report, behind a group that was red for another reason).
    noted=root/'noted.py';noted.write_text('def ship():\n    return 5\n',encoding='utf-8')
    for told in ({'kind':'read','path':str(noted)},{'kind':'edit','edits':[{'path':str(noted),'pairs':[['return 4','return 5']]}]},{'kind':'ran','command':'python noted.py','ok':True,'ms':10}):
        for session in ('contract-outside','no-chat-yet'):
            heard=request(backend,{**body,**told,'session':session,'operation':'prove'},user='proof')
            require(heard['ok'] and isinstance(heard['notes'],list),'a change an outside session told was not heard: '+told['kind'])
    ended=request(backend,{**body,'state':'idle','answer':'Finished: real install and remove receipts captured.','felt':[{'tool':'pack_report','kind':'good','words':'It answered.'}]},user='proof')
    require(ended['ok'] and ended['felt'].get('ok') is not False,'a closing report was refused or lost how the tools felt')
    require(adapter.session_summary(sid).status=='idle','outside idle report not visible')
    other=request(backend,{**body,'operation':'inbox','session':'separate'},user='proof')
    require(not other['messages'] and other['conversationId']!=first['conversationId'],'separate sessions share inbox')
    # An outside agent gets the host's reading with a message that needs one, and nothing extra with a plain one.
    asked='Should the install copy the files or link them? And should remove keep the settings?'
    adapter.start_turn(sid,asked,TurnOptions(),cwd=str(root),run_id='proof-inbox-2',emit=events.append)
    read=request(backend,{**body,'operation':'inbox','after':inbox['next']},user='proof')['messages']
    require([m['text'] for m in read]==[asked] and 'They asked 2 questions' in read[0].get('hostNote','') and 'at least three real options' in read[0]['hostNote'],'outside agent did not get the reading of the message')
    require('hostNote' not in inbox['messages'][0],'a plain message carried a host note')
    require(live_agents_window(backend,adapter,body,request),'sub-agent working window wrong')
    return {'sidebarSession':sid,'steerWithoutModel':True,'durableCursor':True,'projectBound':True,'separateInbox':True,'hostNote':True,'liveAgentsWindow':True}


def live_agents_window(backend, adapter, body, request):
    """An outside chat stays working past five quiet minutes only while its own reported sub-agents (or a wait) are
    live: until the latest estimate plus ten minutes, half an hour without one; a plain report still ends after five
    minutes, and an idle report ends it at once. Time is moved by back-dating the stored report times."""
    from datetime import datetime, timedelta, timezone
    from .ui_command_bus import bus_for
    bus = bus_for(backend.root)
    def age(cid, seconds):
        stamp = (datetime.now(timezone.utc) - timedelta(seconds=seconds)).isoformat().replace('+00:00', 'Z')
        sessions = bus.get('harnessModSessions', {}) or {}; sessions[cid] = {**sessions[cid], 'at': stamp}; bus.put('harnessModSessions', sessions)
        agents = bus.get('harnessModAgents', {}) or {}
        if cid in agents:
            agents[cid] = {**agents[cid], 'at': stamp, 'agents': [{**row, 'reportedAt': stamp} for row in agents[cid].get('agents') or []]}
            bus.put('harnessModAgents', agents)
    def status(session_body, seconds):
        reply = request(backend, session_body, user='proof'); age(reply['conversationId'], seconds)
        return adapter.session_summary(reply['sessionId']).status
    lead = {**body, 'session': 'contract-live-agents', 'state': 'working', 'answer': 'Two helpers running'}
    timed = {**lead, 'agents': [{'name': 'Explore', 'state': 'working', 'etaSeconds': 1800}]}
    checks = [
        status({**lead, 'session': 'contract-plain'}, 400) == 'idle',      # a plain report: five minutes
        status(timed, 900) == 'working',                                   # 15 min into a 30 min estimate
        status(timed, 2300) == 'working',                                  # within the ten-minute grace
        status(timed, 2500) == 'idle',                                     # past estimate plus grace
        status({**lead, 'agents': [{'name': 'Verify', 'state': 'waiting'}]}, 1500) == 'working',   # no estimate: half an hour
        status({**lead, 'agents': [], 'waitingOn': 'the GPU'}, 1700) == 'working',                 # a wait counts too
        status({**lead, 'agents': [{'name': 'Done one', 'state': 'done', 'etaSeconds': 3600}]}, 400) == 'idle',  # finished agents do not
        status({**timed, 'agents': [{'name': 'Long', 'state': 'working', 'etaSeconds': 90000}]}, 6 * 3600 + 60) == 'idle',  # six hours at most
    ]
    request(backend, timed, user='proof')
    ended = request(backend, {**timed, 'state': 'idle', 'answer': 'done'}, user='proof')
    checks.append(adapter.session_summary(ended['sessionId']).status == 'idle')   # idle ends it at once
    if not all(checks): raise ValueError('live agents window: ' + str(checks))
    return True


def bridge_discovery(root):
    """Real HTTP discovery through the pack's command bridge, on this build and empty state."""
    import os
    import subprocess
    import sys
    import threading
    from . import harness_mods as mods
    from .subprocess_utils import hidden_windows_subprocess_kwargs
    from .proof_ports import proof_port
    from .worker_wall import mark_walled, strip_live
    from .web_backend import FluxioWebBackend, _HandshakeSafeThreadingHTTPServer, make_handler
    root = Path(root).resolve()
    require(not root.is_relative_to(mods.REPO), 'HTTP journey needs disposable state')
    mark_walled(root)
    home = root / 'home'
    mods.install('claude-code', home=home)
    pack = home / '.neyvia/mods/packs/claude-code'
    backend = FluxioWebBackend(root / 'state', root / 'static')
    server = _HandshakeSafeThreadingHTTPServer(('127.0.0.1', proof_port(48498)), make_handler(backend))
    origin = 'http://127.0.0.1:' + str(server.server_port)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    adapter = pack / 'adapter.json'
    data = json.loads(adapter.read_text())
    data['backend'] = origin
    adapter.write_text(json.dumps(data), encoding='utf-8')
    env = strip_live(log=False, credentials=True)
    env.update(NEYVIA_PACK_SESSION='parity-release-proof', HOME=str(home), USERPROFILE=str(home))
    observations = []
    try:
        for name, arguments in [('tools_search', {'query': 'helper_start'}), ('status', {})]:
            call = subprocess.run([sys.executable, '-B', str(pack / 'client.py'), 'call', '--tool', name,
                                   '--arguments', json.dumps(arguments)], cwd=root, env=env,
                                  capture_output=True, text=True, encoding='utf-8', errors='replace',
                                  timeout=90, **hidden_windows_subprocess_kwargs())
            require(call.returncode == 0, 'command bridge failed: ' + call.stdout + call.stderr)
            receipt = json.loads(call.stdout)
            require(not receipt.get('isError'), 'command bridge returned an error: ' + call.stdout)
            observations.append({'tool': name, 'result': receipt})
        return {'origin': origin, 'pid': os.getpid(), 'realHTTP': True, 'calls': observations}
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)


def release_parity(root):
    """Drive the actual pre-apply entrypoint on intact and broken frozen route files."""
    import os
    import shutil
    from .harness_mods import REPO, specs
    from .neyvia_apply import check_frozen_routes
    root = Path(root).resolve()
    require(not root.is_relative_to(REPO), 'release check needs disposable state outside the source')
    root.mkdir(parents=True, exist_ok=True)
    backend = (root / 'backend').resolve()
    require(backend.is_relative_to(root), 'frozen fixture escaped scratch root')
    # Unchanged source bytes, not an extracted branch or a mocked check.
    def copy(source, target):
        try: os.link(source, target)
        except OSError: shutil.copy2(source, target)
        return target
    shutil.copytree(REPO / 'src', backend / 'src', copy_function=copy, ignore=shutil.ignore_patterns('__pycache__'))
    for name in ('config', 'manuals', 'docs/manuals', 'docs/standard'):
        if (REPO / name).is_dir():  # an installation and a public copy have the manuals, not these readable views of them
            shutil.copytree(REPO / name, backend / name, copy_function=copy)
    shutil.copytree(REPO / 'plugins', backend / 'plugins', copy_function=copy,
                    ignore=shutil.ignore_patterns('__pycache__', 'parity.json'))
    from .module_plugins import manifests
    for module in manifests():
        for name in module['files']:
            target = (backend / name).resolve()
            require(target.is_relative_to(root), 'module input escaped scratch root')
            if not target.exists():
                target.parent.mkdir(parents=True, exist_ok=True)
                copy(REPO / name, target)
    paths = ['plugins/neyvia-core/parity.json','plugins/neyvia/core/parity.json','plugins/neyvia/parity.json',
             *('plugins/harness-mods/' + identity + '/parity.json' for identity in specs())]
    for name in paths:
        target = (backend / name).resolve()
        require(target.is_relative_to(root), 'manifest escaped scratch root')
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(REPO / name, target)
    good = check_frozen_routes(backend)
    require(good['ok'], 'intact frozen registry rejected')
    rejected = []
    for name, tool in [('plugins/neyvia/parity.json','neyvia.helper.start'),
                       ('plugins/neyvia-core/parity.json','neyvia.job.done'),
                       ('plugins/harness-mods/codex/parity.json','neyvia.redteam.status')]:
        path = backend / name
        before = path.read_bytes()
        data = json.loads(before)
        if isinstance(data['tools'], list): data['tools'].remove(tool)
        else: data['tools'].pop(tool)
        path.write_text(json.dumps(data), encoding='utf-8')
        try:
            check_frozen_routes(backend)
        except RuntimeError as exc:
            require(tool in str(exc), 'pre-apply failure did not name the missing tool')
            rejected.append(tool)
        else:
            raise ValueError('pre-apply accepted a dropped route: ' + tool)
        finally:
            path.write_bytes(before)
    return {'registeredTools': good['registeredTools'], 'actualPreApplyCheck': True, 'missingRoutesRejected': rejected,
            'bridge': bridge_discovery(root / 'journey')}


def self_check(root):
    from .harness_mods import REPO
    root=Path(root)
    require(not root.resolve().is_relative_to(REPO), 'the checks need disposable state outside the source')  # before anything is written there
    root.mkdir(parents=True,exist_ok=True)
    observations=[coverage(root/'catalog'),reversible(root/'install'),linked(root/'sessions'),*helper_observations(root/'helpers'),release_parity(root/'release')]
    return {'ok':True,'contracts':CONTRACTS,'checks':[{'contract':identity,'ok':True} for identity in CONTRACTS],
            'cases':[{'id':identity,'contracts':[identity],'ok':True,'observed':row} for identity,row in zip(CONTRACTS,observations)]}
