"""Durable sidebar report and owner steer path for independently started harnesses."""
from __future__ import annotations
import hashlib
import json
import re
import threading
from pathlib import Path
from .harness_mods import specs

_LOCK = threading.RLock()
DEFINITIONS = [
    ('mods.inspect', 'Read each harness pack, its limitations and exact managed files. Read-only; an optional harness/project selects installed state.',
     {'harness':{'type':'string','enum':sorted(specs())},'project':{'type':'string'}}, []),
    ('mods', 'List, install, update or cleanly remove the shared Neyvia pack for a harness. Inspect the exact changed files. Existing owner permissions apply.',
     {'action':{'type':'string','enum':['list','install','remove','update']}, 'harness':{'type':'string','enum':sorted(specs())}, 'project':{'type':'string'}}, []),
    ('mods.session', 'Connect an outside harness to Neyvia: scoped context, durable owner inbox, and actual work/proof reports in the sidebar. Does not grant permission.',
     {'operation':{'type':'string','enum':['context','inbox','report']}, 'harness':{'type':'string','enum':sorted(specs())},
      'session':{'type':'string','pattern':'^[A-Za-z0-9_-]{1,100}$'}, 'cwd':{'type':'string'},'query':{'type':'string','maxLength':4000},
      'after':{'type':'string'},'state':{'type':'string','enum':['working','idle','error']},'answer':{'type':'string','maxLength':20000}}, ['operation','harness','session','cwd']),
]


def pack_session_id(conversation_id):
    """The report chat's own id: who the outside agent is when it calls tools, and where its inbox is."""
    from .connected_sessions.neyvia import NeyviaAdapter
    return NeyviaAdapter._sid(conversation_id)


# One row per chat (15 Dec): a Claude Code or Codex chat also had a second row, this pack's report chat. The chat list
# folds the report chat into the app's own chat and notes it here; readers of pack records look the chat up through it.
_SHOWN: dict[str, str] = {}


def pack_key(app, native_id):
    """The pack session name an app's own chat reports under (pack_server.harness_session, codex_hook.py), else None."""
    prefix = {'claude-code': 'cc-', 'codex': 'codex-'}.get(app)
    return prefix + hashlib.sha256(str(native_id).encode()).hexdigest()[:32] if prefix else None


def show_under(pack_sid, chat_sid):
    _SHOWN[pack_sid] = chat_sid


def shown_id(session_id):
    """The id the chat list shows for this session: the app's own chat for a folded report chat, else itself."""
    return _SHOWN.get(session_id, session_id)


def merged_into(session_id):
    """The report chats folded into this chat."""
    return [pack for pack, chat in list(_SHOWN.items()) if chat == session_id]


def linked_session_id(conversation_id):
    """The chat a pack record (reported sub-agents, lineage) belongs to on screen."""
    return shown_id(pack_session_id(conversation_id))


ORIGIN_KEYS = ('originator', 'source', 'codexParent', 'parentRun', 'parentChat', 'helperId')


def _origin(body):
    return {key: str(body[key])[:300] for key in ORIGIN_KEYS if isinstance(body.get(key), str) and body.get(key)}


def kind_label(harness, origin):
    """What this outside session is, in the words its sidebar title starts with."""
    if harness == 'codex':
        if origin.get('helperId') or (origin.get('parentRun') or origin.get('parentChat')):
            return 'Codex CLI helper'
        if origin.get('originator') == 'Codex Desktop':
            return 'Codex app'
        if origin.get('source') == 'subagent':
            return 'Codex sub-agent'
        return 'Codex CLI'
    return specs()[harness].label


def session_title(harness, origin, answer):
    first = next((line.strip(' #*-') for line in str(answer or '').splitlines() if line.strip(' #*-')), '')
    first = first[:70].rstrip() + ('…' if len(first) > 70 else '')
    return kind_label(harness, origin) + (' · ' + first if first else '')


def _parent(backend, origin, user):
    """The Neyvia chat that started this session: an inherited chat id or run, or the Codex thread that spawned it."""
    from .neyvia_helpers import resolve_parent
    from .connected_sessions.broker import broker_for
    from .connected_sessions.registry import parse_session_id
    if parse_session_id(origin.get('parentChat', '')):
        return origin['parentChat']
    if origin.get('parentRun'):
        try:
            return resolve_parent(broker_for(backend.root, backend), chat=origin.get('parentChat', ''), run=origin.get('parentRun', ''))
        except Exception:  # noqa: BLE001 - lineage is advisory; the session still reports
            return ''
    if origin.get('codexParent'):
        return pack_session_id(_cid(user, 'codex', origin['codexParent']))  # stored: the stable id, mapped when shown
    return ''


AGENT_STATES = ('working', 'waiting', 'done', 'failed', 'stopped')
AGENTS_SCHEMA = {'type':'array','maxItems':20,'description':'Your own sub-agents right now (shown under this chat in the Agents overview).',
                 'items':{'type':'object','properties':{'name':{'type':'string','maxLength':80},'state':{'type':'string','enum':list(AGENT_STATES)},
                          'step':{'type':'string','maxLength':200},'etaSeconds':{'type':'number','minimum':0},
                          'waitingOn':{'type':'string','maxLength':200}},'required':['name','state'],'additionalProperties':False}}
WAITING_SCHEMA = {'type':'string','maxLength':200,'description':'What this chat waits on now (the GPU, an approval, capacity, another chat); empty when nothing.'}
DEFINITIONS[2][2].update(agents=AGENTS_SCHEMA, waitingOn=WAITING_SCHEMA)


def save_agents(bus, cid, body, state):
    """The outside chat's own sub-agents and what it waits on, as it reported them. Each agent keeps its first
    estimate and the revisions since (a changed etaSeconds), so the overview can say an estimate moved. An idle or
    error report without agents ends the list: a finished chat has no working sub-agents. waitingOn describes the
    chat now: a report without it means it no longer waits. Returns None when there is nothing to keep."""
    from .ui_command_bus import now
    agents = body.get('agents') if 'agents' in body else ([] if state != 'working' else None)
    if agents is not None and (not isinstance(agents, list) or len(agents) > 20):
        raise ValueError('agents is a list of at most 20 {name, state, step?, etaSeconds?, waitingOn?}')
    with _LOCK:
        saved = bus.get('harnessModAgents', {}) or {}
        if cid not in saved and not agents and not body.get('waitingOn'):
            return None      # a plain report from a chat that never listed sub-agents: nothing to store
        entry = dict(saved.get(cid) or {})
        at = now()
        if agents is not None:
            previous = {row.get('name'): row for row in entry.get('agents') or []}
            rows = []
            for raw in agents:
                name = str((raw or {}).get('name') or '').strip()[:80] if isinstance(raw, dict) else ''
                if not name or raw.get('state') not in AGENT_STATES:
                    raise ValueError('Each agent needs a name and a state: ' + ', '.join(AGENT_STATES))
                eta = raw.get('etaSeconds')
                if eta is not None and (isinstance(eta, bool) or not isinstance(eta, (int, float)) or eta < 0):
                    raise ValueError('etaSeconds is a number of seconds from now')
                old = previous.get(name) or {}
                row = {'name': name, 'state': raw['state'], 'step': str(raw.get('step') or '')[:200] or None,
                       'waitingOn': str(raw.get('waitingOn') or '')[:200] or None, 'since': old.get('since') or at,
                       'etaSeconds': eta, 'firstEtaSeconds': old.get('firstEtaSeconds', eta), 'revisions': list(old.get('revisions') or [])}
                if eta is not None and old.get('etaSeconds') is not None and old.get('reportedAt'):
                    from datetime import datetime
                    passed = (datetime.fromisoformat(at.replace('Z', '+00:00')) - datetime.fromisoformat(old['reportedAt'].replace('Z', '+00:00'))).total_seconds()
                    expected = old['etaSeconds'] - passed
                    if abs(eta - expected) >= max(60, 0.15 * max(expected, 1)):  # a real change, not the clock running down
                        row['revisions'] = (row['revisions'] + [{'at': at, 'remainingSeconds': eta, 'reason': row['step'] or 'estimate changed'}])[-10:]
                row['reportedAt'] = at
                rows.append(row)
            entry['agents'] = rows
        entry['waitingOn'] = (str(body.get('waitingOn') or '')[:200] or None) if state == 'working' else None
        entry['at'] = at
        saved[cid] = entry
        bus.put('harnessModAgents', dict(sorted(saved.items(), key=lambda kv: kv[1].get('at', ''))[-300:]))
    return {'agents': len(entry.get('agents') or []), 'waitingOn': entry.get('waitingOn')}


REPORT_WINDOW = 300.0         # a plain working report keeps the chat working this long
AGENT_GRACE = 600.0           # past a live sub-agent's own estimate before the chat stops looking busy
UNTIMED_AGENT_WINDOW = 1800.0  # a live sub-agent (or a wait) without an estimate
OUTSIDE_SILENCE = 6 * 3600.0  # never longer than the outside-chat timer rule (timer_reassessment)


def _stamp(value):
    from datetime import datetime
    try: return datetime.fromisoformat(str(value).replace('Z', '+00:00')).timestamp()
    except (TypeError, ValueError): return None


def working_until(session_state, agents_entry):
    """Until when (epoch seconds) an outside chat counts as working; None when it does not (3 Dec 2026).
    A working report keeps it working for five minutes. A chat whose own sub-agents are running, or that waits on
    the GPU, an approval or capacity, often goes quiet longer: it then stays working until the latest live
    sub-agent's estimate plus ten minutes, half an hour when none gave an estimate, and never more than six hours
    after its last working report. An idle or error report ends it at once (save_agents clears the list)."""
    state = session_state or {}
    last = _stamp(state.get('at')) if state.get('state') == 'working' else None
    if last is None:
        return None
    until = last + REPORT_WINDOW
    entry = agents_entry or {}
    anchor = _stamp(entry.get('at'))
    if anchor is not None:
        for row in entry.get('agents') or []:
            if row.get('state') not in ('working', 'waiting'):
                continue
            eta, at = row.get('etaSeconds'), _stamp(row.get('reportedAt')) or anchor
            timed = isinstance(eta, (int, float)) and not isinstance(eta, bool)
            until = max(until, at + eta + AGENT_GRACE if timed else anchor + UNTIMED_AGENT_WINDOW)
        if entry.get('waitingOn'):
            until = max(until, anchor + UNTIMED_AGENT_WINDOW)
    return min(until, last + OUTSIDE_SILENCE)


def _cid(user, harness, session):
    return 'mod_' + hashlib.sha256((user+'\0'+harness+'\0'+session).encode()).hexdigest()[:32]


def request(backend, body, *, user):
    harness, session = str(body.get('harness') or ''), str(body.get('session') or '')
    if harness not in specs() or not re.fullmatch('[A-Za-z0-9_-]{1,100}', session): raise ValueError('Choose a known harness and a unique session id')
    operation = body.get('operation')
    if operation not in {'context','inbox','report','prove'}: raise ValueError('Choose context, inbox, report or prove')
    cwd = Path(str(body.get('cwd') or '')).expanduser().resolve()
    if not body.get('cwd') or not cwd.is_dir(): raise ValueError('The outside session needs its actual working folder')
    cid = _cid(user, harness, session)
    from .prove import turn as change_watch
    store = backend.conversation_store
    if operation == 'prove':  # what it just edited or ran; the answer is what the change itself says (prove/turn.py)
        try: title = store.get_conversation(cid,include_semantic=False).get('title') or ''
        except KeyError: title = ''
        return {'ok':True,**change_watch.told(cid,{**body,'folder':str(cwd)},root=backend.root,title=title)}
    from .ui_command_bus import bus_for, now
    bus=bus_for(backend.root)
    with _LOCK:
        origins=bus.get('harnessModOrigins',{}) or {}
        origin={**(origins.get(cid) or {}),**_origin(body)}
        if origin and origin != origins.get(cid):
            # Kept until the first real report names the chat; bounded so a long-lived PC never grows it.
            origins[cid]={**origin,'at':now()};bus.put('harnessModOrigins',dict(sorted(origins.items(),key=lambda kv:kv[1].get('at',''))[-500:]))
        try: row = store.get_conversation(cid,include_semantic=False)
        except KeyError:
            row = None
            parent=_parent(backend,origin,user) if operation == 'report' or operation == 'context' else ''
            task=str(body.get('task') or body.get('query') or '').strip()[:4000]  # the hook sends the CLI's prompt as its query
            if operation == 'report' or (operation == 'context' and parent and task):
                # Only real reported work makes a sidebar chat, or a CLI started under a Neyvia chat (shown linked under
                # it at its first prompt). Context, inbox and tool calls of anything else never do (delegation-findings.md).
                row = store.create_conversation(conversation_id=cid,title=session_title(harness,origin,body.get('answer') if operation == 'report' else task),title_mode='off',
                    metadata={'externalPack':{'harness':harness,'session':session,**origin},'workspacePath':str(cwd),'runtimeId':harness,
                              **({'parentSessionId':parent} if parent else {}),**({'helperId':origin['helperId']} if origin.get('helperId') else {})})
                if operation == 'context':
                    # Its task as an opening note (never a user turn: the inbox would hand its own prompt back to it as an owner message).
                    store.append_turn(cid,role='assistant',content='Started with this task:\n\n'+task,source='harness-pack',
                                      metadata={'runtimeResult':{'runtime':harness,'status':'running'},'externalPackState':'working'})
                    states=bus.get('harnessModSessions',{}) or {}
                    states[cid]={'state':'working','at':now()};bus.put('harnessModSessions',states)
        if row is not None:
            if row.get('deletedAt'): raise ValueError('This linked chat was deleted. Start a new pack session.')
            if row['metadata'].get('workspacePath') != str(cwd): raise ValueError('A pack session cannot change its project binding')
        result = {'ok':True,'conversationId':cid,'sessionId':pack_session_id(cid),'harness':harness,'cwd':str(cwd),'linked':row is not None,
                  'delivery':'Messages are delivered when the outside agent calls pack_inbox. Neyvia does not take over its provider or start another agent.'}
        if operation == 'report':
            state, answer = body.get('state'), body.get('answer')
            if state not in {'working','idle','error'} or not isinstance(answer,str) or not answer.strip() or len(answer)>20000:
                raise ValueError('A report needs working, idle or error and the actual answer (up to 20000 characters)')
            turn=store.append_turn(cid,role='assistant',content=answer,source='harness-pack',metadata={'runtimeResult':{'runtime':harness,'status':'running' if state=='working' else 'failed' if state=='error' else 'completed'},'externalPackState':state})
            states=bus.get('harnessModSessions',{}) or {}
            states[cid]={'state':state,'at':now()};bus.put('harnessModSessions',states)
            result['reportTurnId']=turn['turnId']
            if state == 'idle':
                change_watch.told(cid,{'kind':'ended','answer':answer},root=backend.root)
                # External engines finish through this route, outside the native turn broker.
                try:
                    from .agent_cleanup import schedule
                    from .connected_sessions.broker import broker_for
                    result['cleanupQueued'] = schedule(backend.root, broker=broker_for(backend.root, backend))
                except Exception:  # an unavailable broker must not prevent a completion report
                    result['cleanupQueued'] = False
            saved_agents=save_agents(bus,cid,body,state)
            if saved_agents is not None: result['agents']=saved_agents
            if body.get('felt'):
                # How the tools felt this turn: the agent's own impression, kept apart as felt (never proof).
                from .tool_feelings import record as record_felt
                try:
                    result['felt']=record_felt(backend.root,{'notes':body['felt']},session=cid,harness=harness,source='pack')
                except ValueError as exc:
                    result['felt']={'ok':False,'error':str(exc)}
            elif state=='idle':
                result['feltHint']='Optional next time: felt=[{tool, kind, words}] says how the tools felt (confusing, slow, missing, misleading or good).'
        elif operation == 'inbox' and row is None:
            result.update(messages=[],next=str(body.get('after') or ''))
        elif operation == 'inbox':
            # SQL cursor is scoped to this conversation. No truncation can skip
            # an unread owner message; return oldest first and acknowledge by id.
            with store._connection() as connection:
                after=str(body.get('after') or '')
                boundary=connection.execute('SELECT created_at FROM conversation_turns WHERE conversation_id=? AND turn_id=? AND role=?',(cid,after,'user')).fetchone() if after else None
                if after and not boundary: raise ValueError('Inbox cursor does not belong to this outside session')
                query='SELECT turn_id,content,created_at,metadata_json FROM conversation_turns WHERE conversation_id=? AND role=?'
                args=[cid,'user']
                if boundary:
                    query+=' AND (created_at > ? OR (created_at=? AND turn_id>?))';args.extend([boundary[0],boundary[0],after])
                rows=connection.execute(query+' ORDER BY created_at,turn_id LIMIT 100',args).fetchall()
            # Each message carries the host's reading of it (turn_brief.py): the questions to answer, whether it is a
            # choice or a request for a verdict, and what Neyvia remembers that bears on it. Absent for a plain ask.
            from .turn_brief import turn_brief
            def delivered(r):
                # Where exactly the person's comments are goes beside their words, which are all the chat shows.
                note='\n'.join(part for part in (turn_brief(r[1],backend.root),json.loads(r[3] or '{}').get('commentPlaces')) if part)
                return {'id':r[0],'text':r[1],'at':r[2],**({'hostNote':note} if note else {})}
            result.update(messages=[delivered(r) for r in rows],next=rows[-1][0] if rows else after)
        else:
            from .neyvia_memory_tools import agent_call
            from .learned_rules import lines
            query=str(body.get('query') or '')[:4000]
            memory=agent_call(backend,user,'memory.recall',{'situation':{'task':query,'app':harness},'budget':1024,'destination':'provider'},project=cwd,source_id='harness-pack:'+cid)
            primer=(Path(__file__).resolve().parents[2]/'docs/standard/1.1/primer.md').read_text(encoding='utf-8')
            from .report_cards import prompt as report_card_prompt
            from .cl.protocol import STORAGE_NOTE
            primer += "\n" + STORAGE_NOTE + "\n" + report_card_prompt()
            standing=lines(backend.root,scope=str(cwd))
            try:  # N6: the person's said memories stand beside the stated rules, the same lines a Neyvia-started chat gets
                from .said_memory import pack_lines
                standing+=pack_lines(backend,user,cwd,'harness-pack:'+cid)
            except Exception:  # noqa: BLE001 - optional memory never blocks pack_context
                pass
            result.update(primer=primer,memory=memory,standingLines=standing,
                          next='Read the relevant manual and discover judge checkpoint/contest tools where exported; call pack_inbox during work and pack_report with actual proof before finishing.')
            from .intent_brief import begin_pack
            result.update(begin_pack(backend, body, result))
    return result


def call(service,name,args):
    if name=='mods.inspect':
        from .harness_mods import catalog
        result=catalog()
        identity=args.get('harness')
        if identity:
            row=next(row for row in result['harnesses'] if row['id']==identity)
            result['installed']=row['native'] or any(not args.get('project') or install.get('project')==str(Path(args['project']).resolve()) for install in row['installs'])
            result['harnesses']=[row]
        return result
    if name=='mods':
        from .harness_mods import catalog, install, remove, running_backend, update_installed
        action=args.get('action','list')
        if action=='list': return catalog()
        if action=='update': return update_installed()
        identity=str(args.get('harness') or '')
        if action=='install': return install(identity,project=args.get('project'),backend=running_backend())
        if action=='remove': return remove(identity,project=args.get('project'))
        raise ValueError('Unknown pack action')
    if service.backend is None: raise ValueError('Start Neyvia to connect an outside session')
    return request(service.backend,args,user=service.backend.username)


def _for_pack(root, cid, name, work):
    """What this session's call answers, as far as its model may read of other chats (chat_reading)."""
    from .chat_reading import shown
    from .chat_sharing import for_this_chat
    return for_this_chat(root,lambda: shown(root,name,work()),{'session_id':pack_session_id(cid)})()


def tool_request(backend, body, *, user):
    """Same owner CL gateway and registry, without a Claude runtime prerequisite."""
    from .harness_mods import policy
    from .neyvia_workspace_tools import workspace_for
    from .neyvia_cl import call_owner, owner_protocol
    from .connected_sessions.authors import Sender, sender_scope
    from .chat_work import CALLER_CHAT
    session, harness = str(body.get('session') or ''), str(body.get('harness') or '')
    cwd = Path(str(body.get('cwd') or '')).resolve()
    if harness not in specs() or not re.fullmatch('[A-Za-z0-9_-]{1,100}',session) or not body.get('cwd') or not cwd.is_dir():
        raise ValueError('Tools require a known harness, session and working folder')
    cid=_cid(user,harness,session)
    try:
        existing=backend.conversation_store.get_conversation(cid,include_semantic=False)
        if existing['metadata'].get('workspacePath') != str(cwd): raise ValueError('The pack session is bound to another project')
        if existing.get('deletedAt'): raise ValueError('The linked chat was deleted; start a new pack session')
        shown=True
    except KeyError:
        shown=False
        # A tool call is not a chat: no sidebar row until the session reports real work (before, every Codex process
        # made a stray row here, delegation-findings.md). Its origin is kept for that first report.
        request(backend,{'operation':'inbox','harness':harness,'session':session,'cwd':str(cwd),
                         **{key:body[key] for key in ORIGIN_KEYS if isinstance(body.get(key),str)}},user=user)
    name, arguments = str(body.get('tool') or ''), body.get('args') or body.get('arguments') or {}
    if not isinstance(arguments,dict): raise ValueError('Tool arguments must be an object')
    from . import tool_doors
    from .caller_paths import calling_from
    from .claude_code_host import catalog_tools
    listed={row['neyviaName']:row for row in catalog_tools(backend.root)}
    if name in {'neyvia.tools.search','neyvia.tools.describe'}:
        from .tool_map import describe, search
        if name.endswith('search'):
            return {'ok':True,'result':search([{'name':key,'description':row['description']} for key,row in listed.items()],
                                              arguments.get('query'),arguments.get('limit'),backend.root)}
        wanted=str(arguments.get('name') or arguments.get('tool') or '')  # tools_call names it `tool`; accept both
        found=listed.get(tool_doors.resolve_name(wanted,listed))
        return ({'ok':True,'result':describe(found['neyviaName'],found['description'],found['inputSchema'])} if found
                else {'ok':False,'result':{},'error':tool_doors.unknown(wanted,listed)})
    offered=policy()['tools']
    name=tool_doors.resolve_name(name,offered) or name
    if name not in offered: raise ValueError(tool_doors.unknown(name,offered))
    rows=tool_doors.listed_specs([listed[key] for key in offered if key in listed])
    if tool_doors.door_of(name):
        # A door calls the exact tool through this same function, so the pack's policy and owner gateway decide as always.
        return tool_doors.through(name,arguments,lambda tool,given: tool_request(backend,{**body,'tool':tool,'args':given},user=user),
                                  rows,folder=str(cwd),search=lambda query,limit: tool_request(
                                      backend,{**body,'tool':tool_doors.SEARCH,'args':{'query':query,'limit':limit}},user=user))
    if not body.get('fitted'):
        # Near names and shapes are read as meant, and a relative path means this session's folder (caller_paths.py),
        # for the calls inside a CL program too.
        fitted,read_as=tool_doors.entering(rows.get(name),arguments,str(cwd),backend.root)
        with calling_from(cwd):
            answer=tool_request(backend,{**body,'tool':name,'args':fitted,'fitted':True},user=user)
        return tool_doors.noted(answer,read_as)
    from .caller_paths import elsewhere_refusal
    refused=elsewhere_refusal(backend.root,name,arguments,folders=(cwd,),client={'app':harness,'chatId':pack_session_id(cid)})
    if refused: return {'ok':False,'error':refused}
    if name=='neyvia.mods.session':
        return {'ok':True,'result':request(backend,{**arguments,'harness':harness,'session':session,'cwd':str(cwd)},user=user)}
    if name.startswith('neyvia.memory.'):
        from .neyvia_memory_tools import agent_call
        return {'ok':True,'result':agent_call(backend,user,name,arguments,project=cwd,source_id='harness-pack:'+cid)}
    if name=='neyvia.prove':
        # It runs the agent's own check: here only for a session that never asks before commands, else as a line for its
        # own terminal (prove/tool.py).
        from .prove import tool, turn
        watch=turn.known(cid)
        answer=tool.call(arguments,folder=cwd,state_root=turn.state_root(backend.root),chat=watch.chat if watch else {'id':cid,'title':specs()[harness].label},may_run=bool(watch and watch.may_run))
        return answer if answer.get('ok') is False else {'ok':True,'result':answer}
    if name.startswith('neyvia.atlas.'):
        # Idea Atlas calls only write the atlas's own notes (.neyvia/idea-atlas), so they run in process as in the
        # Claude Code mod; evidence files are read from this session's folder. Before 18 Nov they went through the
        # owner CL gateway, which refused every one (cl_goal_required): Codex and other packs could not use the atlas.
        from .atlas_tools import call as atlas_call
        try:
            return {'ok':True,'result':_for_pack(backend.root,cid,name,lambda: atlas_call(backend.root,name,arguments,evidence_root=cwd,chat=pack_session_id(cid)))}
        except ValueError as exc:
            return {'ok':False,'error':str(exc)[:500]}
    if name=='neyvia.connections.tool_server':
        # Adding one and every change it makes ask the person themselves (mcp_own_servers.py, mcp_broker.py).
        from .mcp_own_servers import call as tool_server
        from .neyvia_workspace_tools import workspace_for
        caller=CALLER_CHAT.set(pack_session_id(cid))
        try:
            answer=tool_server(workspace_for(backend.root,backend),arguments)
        except (ValueError,PermissionError,OSError) as exc:
            return {'ok':False,'error':str(exc)[:2000]}
        finally:
            CALLER_CHAT.reset(caller)
        return {'ok':answer.get('ok') is not False,'result':answer,**({'error':str(answer.get('error') or answer.get('message') or answer.get('status'))[:2000]} if answer.get('ok') is False else {})}
    if name.startswith('neyvia.team.') and name != 'neyvia.team.start':
        # Team board calls (team_tools.py) only read or write the team's own record, and team.direct reaches only the
        # chats of a team this chat directs, so they run in process like the atlas. Through the owner CL gateway every
        # team.post from a pack member was refused first (cl_goal_required), a wasted turn per version during a live run.
        # team.start launches model chats and keeps the gateway route.
        from .team_tools import call as team_call
        from .neyvia_workspace_tools import workspace_for
        from .neyvia_agentview import AGENT_CLIENT
        sid=pack_session_id(cid)
        caller=CALLER_CHAT.set(sid);agent=AGENT_CLIENT.set({'app':harness,'chatId':sid,'title':specs()[harness].label})
        try:
            return {'ok':True,'result':team_call(workspace_for(backend.root,backend),name.removeprefix('neyvia.'),arguments)}
        except (ValueError,PermissionError,KeyError) as exc:
            return {'ok':False,'error':str(exc)[:500]}
        finally:
            AGENT_CLIENT.reset(agent);CALLER_CHAT.reset(caller)
    if name in {'neyvia.work.claim','neyvia.work.release','neyvia.work.list'}:
        # The work board's coordination verbs run in process, on the same board file as the Claude Code mod's edit
        # guard and its work.list (4 Dec: through the owner CL gateway every work.claim answered cl_goal_required, and a
        # CL claim was held as the pack's linked chat, so the guard then refused the same chat's own writes). A Claude
        # Code pack claims as the Claude session (CLAUDE_CODE_SESSION_ID, sent by pack_server), the id the guard uses.
        from .neyvia_awareness import call as board_call
        from .neyvia_workspace_tools import workspace_for
        claude=str(body.get('claudeSession') or '')
        chat=claude if harness=='claude-code' and re.fullmatch('[A-Za-z0-9_-]{8,100}',claude) else pack_session_id(cid)
        short=name.removeprefix('neyvia.')
        args={**arguments,'chat':chat,'app':harness,'agent':str(arguments.get('agent') or specs()[harness].label)} if short=='work.claim' else arguments
        try:
            return {'ok':True,'result':_for_pack(backend.root,cid,name,lambda: board_call(workspace_for(backend.root,backend),short,args))}
        except (ValueError,PermissionError,KeyError,TimeoutError,RuntimeError) as exc:
            return {'ok':False,'error':str(exc)[:2000]}
    if name in {'neyvia.cl','neyvia.manual.run','neyvia.manual.observe','neyvia.manual.script.run','neyvia.manual.recover'}:
        arguments={**arguments,'scopeTools':policy()['tools']}
    if name=='neyvia.helper.start' and not shown:
        # Handing work on is real work: the session shows, so its helper has a parent you can see and open.
        brief=str(arguments.get('brief') or '').strip() or 'a helper'
        request(backend,{'operation':'report','harness':harness,'session':session,'cwd':str(cwd),'state':'working',
                         'answer':'Handing part of the work to a helper: '+brief[:300],
                         **{key:body[key] for key in ORIGIN_KEYS if isinstance(body.get(key),str)}},user=user)
    from .cl.craft_effects import CHAT
    from .neyvia_agentview import AGENT_CLIENT
    sid=pack_session_id(cid)
    from .cl.host import ARTIFACT_SCOPE
    # done()'s document and visual checks sweep this session's own folder (time-boxed), never the service root:
    # the owner gateway is rooted at the service, whose walk took 2-4 min under the CL lock (7 Dec).
    scope=ARTIFACT_SCOPE.set(str(cwd))
    chat=CHAT.set(sid);caller=CALLER_CHAT.set(sid);agent=AGENT_CLIENT.set({'app':harness,'chatId':sid,'title':specs()[harness].label})
    try:
        with sender_scope(Sender('agent',sid,'harness-pack')):
            auth={'username':user,'sessionId':'harness-pack-'+cid}
            workspace=workspace_for(backend.root,backend)
            protocol=owner_protocol(workspace,auth,backend.username)
            from .neyvia_memory_tools import agent_scope
            protocol.gateway.memory_context=agent_scope(backend,user,project=cwd,source_id='harness-pack:'+cid)
            if name in {'neyvia.helper.start', 'neyvia.helper.stop'}:
                # Answered in seconds with the requestId and the observed state (admitted, queued, refused...). The
                # former G/do/done launch program waited on done()'s whole-root deliverable scan under this chat's CL
                # lock: 2-4 min on 7 Dec, so admitted starts came back as client timeouts and were retried.
                from .neyvia_helpers import pack_call
                if 'neyvia.helper.list' not in policy()['tools']:
                    raise PermissionError('The pack requires its parent-scoped helper observer')
                result = pack_call(protocol.gateway, name, arguments)
            else:
                # This chat's own claim or project folder: one direct call (neyvia_cl.own_call); anything else
                # keeps the owner CL gate and its recipe.
                from .neyvia_cl import own_call
                result=own_call(protocol,workspace.bus.root,name,arguments,chat=sid,folder=str(cwd),agent=specs()[harness].label)
                if result is None:
                    result=call_owner(workspace,name,arguments,session=auth,owner=backend.username,protocol=protocol)
            from .neyvia_cl import partial_batch
            result=partial_batch(name,result)
        return {'ok':not (isinstance(result,dict) and result.get('ok') is False),'result':result}
    finally:
        AGENT_CLIENT.reset(agent);CALLER_CHAT.reset(caller);CHAT.reset(chat);ARTIFACT_SCOPE.reset(scope)
