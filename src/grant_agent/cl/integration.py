"""Adapt the grounded manual archive and original gateway to CL 1.1."""
from __future__ import annotations

from copy import deepcopy
from dataclasses import fields
import json
import os
import hashlib
from pathlib import Path
import re

from contextvars import ContextVar

from .host import HostContext, AUTO_FIELDS, RanUnread, TARGET_FIELDS, unwrap
from .tokens import count_tokens

# The native action a CL host is dispatching right now ({'tool', 'actionId'}), for the loopback
# forwarder in a worker process (neyvia_ui_client.call_tool). Empty outside a host dispatch.
BOUND_DISPATCH: ContextVar = ContextVar('cl_bound_dispatch', default=None)


HELP_GOAL_CHARS = 300


def compact_help(layer, lines, summaries=None, checks=()):
    """help(layer) at level 1: the layer's actions, its own procedures with what each is for, and other manuals'
    procedures that use this layer by name only, like its own ``checks`` (procedures that take nothing and ask
    nothing: they prove the app rather than do a task). The goal a procedure is checked by is the host's work, so level 1 gives
    its words (``summaries``) and help(layer, 2) the whole expression. On 2 Nov a one-folder chat got 61k characters of
    help("workspace") (110 procedures from 20 manuals, one G of 4.7k) and resent it with every request: 342k tokens.
    NEYVIA_CL_HELP_FULL=1 gives the old full level 1."""
    import os
    if os.environ.get('NEYVIA_CL_HELP_FULL') == '1':
        return lines
    own = {layer, 'computer-use' if layer == 'cua' else layer}
    kept, others, proving, keep_choices = [], {}, [], True
    for line in lines:
        if line.startswith('J '):  # a choice of the procedure line above it
            if keep_choices: kept.append(line)
            continue
        if line.startswith('P ') or line.startswith('F ') and line.endswith('lacks a grounded procedure G; unavailable'):
            name = line[2:].split('(', 1)[0].split(' ', 1)[0]
            manual, _, short = name.partition('.')
            keep_choices = manual in own or not short
            if not keep_choices:
                if line.startswith('P '): others.setdefault(manual, []).append(short)
                continue
            if line.startswith('P ') and (words := (summaries or {}).get(name)):
                if short.startswith('verify-effect-'):
                    continue  # one change with its check: the host checks every change by itself now
                if name in checks:
                    proving.append(short)
                    continue
                signature = line.split(') G: ', 1)[0].split(') checks its own G', 1)[0]
                line = signature + ') -- ' + ' '.join(words.split())[:160]
            elif line.startswith('P ') and len(line) > HELP_GOAL_CHARS + 120:
                head, sep, tail = line.rpartition('; write no G for it')
                if not sep: head, tail = line, ''
                cut = max(HELP_GOAL_CHARS, max(head.find(') G: '), head.find(') checks its own G')) + 160)
                if len(head) > cut + 60:  # the signature always stays whole; only the goal is cut
                    head = head[:cut] + ' ... (whole G: help("' + layer + '", 2))'
                line = head + sep + tail
        kept.append(line)
    if proving:
        kept.append('P self-checks of this layer, by name: ' + ', '.join(proving))
    if others:
        kept.append('P in other manuals, by name (help("' + layer + '", 2) shows each): '
                    + '; '.join(manual + ': ' + ', '.join(names) for manual, names in sorted(others.items())))
    return kept


def learned_lines(layer):
    """What this PC learned from normal use, as lines of the manual it belongs to (ideas 35/47): the person's corrections
    made in two chats (X, with the C check a rejection added) in the manual of how they work (paul_manual.home), and a tool error that kept repeating
    in that tool's own layer. Each line keeps its id; learned_rules.remove(id) or the memory panel removes it, and
    NEYVIA_LEARNING=0 (or NEYVIA_LEARNED_IN_MANUALS=0) leaves the manuals as shipped."""
    if os.environ.get('NEYVIA_LEARNED_IN_MANUALS', '1') == '0':
        return []
    try:
        from .. import learned_rules
        from ..paul_manual import home
        personal = home()
        rules = learned_rules.active(scope='pc')
    except Exception:  # noqa: BLE001 - the shipped manual stays usable without the learned store
        return []
    out = []
    for rule in sorted(rules, key=lambda row: (-int(row.get('count', 0)), row['id'])):
        line = learned_rules.wording(rule)
        if rule.get('kind') == 'correction':
            if layer != personal:
                continue
        else:
            named = line[2:].split(':', 1)[0].split(' ', 1)[0] if line.startswith('X ') else ''
            if not named or named.replace('neyvia.', '', 1).split('.', 1)[0] != layer:
                continue
        out.append(line + '  (learned, ' + rule['id'] + ')')
        if rule.get('check'):
            out.append(str(rule['check']))
    return out[:24]

def index_lines():
    from ..neyvia_manuals import compiled_index_lines, records
    cached = compiled_index_lines()
    if cached is not None:
        return cached
    lines = []
    for record in records():
        words = record['description'].replace('\n',' ').split()
        line = 'L ' + ('cua' if record['id']=='computer-use' else record['id']) + ' v2 -- '
        while words and count_tokens(line + ' '.join(words)) > 20: words.pop()
        lines.append(line + ' '.join(words))
    return lines


def _expression(value):
    if isinstance(value, dict) and len(value) == 1:
        if '$input' in value or '$path' in value: return str(next(iter(value.values())))
        if '$result' in value: return str(value['$result'])
    if isinstance(value, dict): return '{' + ', '.join(json.dumps(k)+': '+_expression(v) for k,v in value.items()) + '}'
    if isinstance(value, list): return '['+', '.join(_expression(v) for v in value)+']'
    return repr(value)


def _call(tool, arguments):
    return tool + '(' + ', '.join(key+'='+_expression(value) for key,value in arguments.items()) + ')'


def _goal(check):
    observer = _call(check['tool'].removeprefix('neyvia.'),{key:value for key,value in check['args'].items() if key not in AUTO_FIELDS})
    rule = check['expect']
    path = rule.get('path','')
    if isinstance(path,str): path = [part for part in path.split('.') if part]
    for part in path:
        observer += '['+_expression(part)+']'
    if rule['op'] == 'exists': return observer + ' != None'
    if rule['op'] == 'schema': return 'matches('+observer+', '+_expression(rule.get('schema', rule.get('value',{})))+')'
    value = _expression(rule.get('value'))
    if rule['op'] == 'eq': return observer+' == '+value
    if rule['op'] in {'contains','includes'}: return value+' in '+observer
    raise ValueError('Unknown grounded goal predicate: '+str(rule['op']))


def procedure_goal(chapter, procedure):
    goals = []
    for step in procedure["steps"]:
        if step.get("check"):
            goal = _goal(chapter["checks"][step["check"]])
            if step.get("when"):
                gate = step["when"]
                goal = "(" + gate["judge"].replace("-", "_") + " != " + repr(gate["option"]) + " or (" + goal + "))"
            goals.append("(" + goal + ")")
    return " and ".join(goals) or None


def make_host(protocol):
    from ..neyvia_manuals import records, get_manual, install_guard_images
    if protocol.manual_documents:
        install_guard_images()
    gateway = protocol.gateway
    tools = []
    from ..proofs_d_native import check_catalog
    for spec in gateway.native._specs.values():
        if spec.name in {'neyvia.cl','neyvia.cl.describe'}: continue
        row = {field.name:getattr(spec,field.name) for field in fields(spec)}
        row['inputSchema'] = spec.input_schema
        row.pop('input_schema', None)
        check_catalog(row, spec, True)
        name = spec.name.removeprefix('neyvia.')
        # Exact argument-dependent classification runs when the tool is read or
        # called. Building an unrelated catalog must not import every observer.
        tools.append({**row,'name':name,'registered':spec.name,'annotations':{'readOnlyHint':spec.mutability_class == 'read'}})
    procedures, pitfalls = {}, {}
    for record in records():
        if record['id'] not in protocol.manual_documents:
            continue
        model_layer = 'cua' if record['id']=='computer-use' else record['id']
        data = protocol.manual_documents[record['id']]
        for chapter_name,chapter in data['chapters'].items():
            for row in chapter['pitfalls']:
                line = 'X '+row['failure'].replace('\n',' ')+' -> '+row['recovery'].replace('\n',' ')
                for key in AUTO_FIELDS:
                    line = re.sub(r'\b'+re.escape(key)+r'\b', 'host-managed value', line)
                pitfalls.setdefault(model_layer,[]).append(line)
            for name,proc in chapter['procedures'].items():
                inputs = deepcopy(proc['inputs'])
                for key in list(inputs.get('properties',{})):
                    if key in AUTO_FIELDS:
                        inputs['properties'].pop(key)
                        inputs['required'] = [x for x in inputs.get('required',[]) if x != key]
                choices = {}
                choice_aliases = {key:key.replace('-', '_') for key in chapter['judge']}
                steps = []
                for step in proc['steps']:
                    if 'judge' in step:
                        row = chapter['judge'][step['judge']]
                        key = choice_aliases[step['judge']]
                        choices[key] = {'options':row['options'],'question':row['question']}
                        inputs['properties'][key] = {'type':'string','enum':row['options']}
                        steps.append({'judge':key})
                    else:
                        action = chapter['actions'][step['action']]
                        tool = action['tool'].removeprefix('neyvia.')
                        # Step values stay structured: the normal resolver handles
                        # references to saved results without model-visible stamps.
                        args = {k:v for k,v in step['args'].items() if k not in AUTO_FIELDS}
                        # A program, browser, session or window the caller names in the run is the one the step acts on.
                        named = {k:v['$input'] for k,v in step['args'].items() if k in TARGET_FIELDS and isinstance(v,dict) and set(v) == {'$input'}}
                        compiled = {'tool':tool,'args':args,**({'named':named} if named else {}),'procedure':model_layer+'.'+name,**{k:v for k,v in step.items() if k in {'save','when'}}}
                        if compiled.get('when'):
                            compiled['when'] = {**compiled['when'], 'judge':choice_aliases[compiled['when']['judge']]}
                        steps.append(compiled)
                        if step.get('check'):
                            check = chapter['checks'][step['check']]
                            compiled['check_factory'] = (lambda args, environment, check=check, step=step:
                                protocol.bound_check(step, check, {**environment, **args}))
                # An unmapped procedure is refused; no existence-only invented G.
                procedures[model_layer+'.'+name] = {'inputs':inputs,'steps':steps,'choices':choices,
                    'goal':procedure_goal(chapter, proc),
                    'layers':{model_layer, *[step['tool'].split('.')[0] for step in steps if 'tool' in step]},
                    'summary':proc['goal'],'root':gateway.root}
                expression = procedures[model_layer+'.'+name]['goal']
                if expression:
                    # Compile authored guards when installing the procedure. An invalid
                    # guard keeps its original error at the point it would be evaluated.
                    from neyvia_cl.goal_compiler import compile_goal
                    try:
                        compile_goal(expression)
                    except (ValueError, SyntaxError):
                        pass
                # Every change has a check of its own now (an effect module, or cl/host_effects), so a procedure that
                # changes something is checked by its steps' effects and one that only reads needs no G at all.
                mutations = [step for step in steps if 'tool' in step and protocol._mutating(protocol.resolve_name(step['tool']), step['args'])]
                procedures[model_layer+'.'+name].update(effect_goal=bool(mutations), reads_only=not mutations)
    dispatched = {}
    def dispatch(name,args,action_id=''):
        exact = protocol.resolve_name(name)
        if protocol.scope is not None and exact not in protocol.scope:
            raise ValueError('Action is outside this adapter\'s existing tool scope: '+exact)
        refusal = protocol.grant_refusal(exact,args) if protocol._mutating(exact,args) else None
        if refusal:
            return {'ok':False,'status':'ask','approvalRequested':False,'executionStatus':'not_started','error':refusal}
        from ..native_access import inner_call
        inner = inner_call(exact,args)
        while inner:
            if protocol.scope is not None and inner[0] not in protocol.scope:
                raise ValueError('App observer is outside this adapter scope')
            inner = inner_call(*inner)
        # A worker process forwards neyvia.* calls to the owner service (neyvia_ui_client); this host already
        # bound the action to its observer, so the hop carries the binding and the owner executes it directly.
        token = BOUND_DISPATCH.set({'tool': exact, 'actionId': action_id})
        from ..native_tools import BEGUN
        begun = []
        noted = BEGUN.set(begun)
        result = None
        try:
            result = gateway.call_native(exact,args,action_id=action_id)
            if exact == 'terminal.exec': dispatched[exact] = deepcopy(result)
            return protocol.action_output(exact, result)
        except Exception as exc:
            # The tool had begun (or had answered): what failed is keeping or reading its record, not the change.
            if result is not None or exact in begun: raise RanUnread(str(exc) or type(exc).__name__) from exc
            raise
        finally:
            BEGUN.reset(noted)
            BOUND_DISPATCH.reset(token)
    def context_session(args, latest):
        if not gateway.work_scope:
            raise ValueError('Context operations require the current scoped session')
        return gateway.work_scope

    def host_session(args, latest):
        # Managed host sessions are a different identity from the chat session.
        # Fill it only from a real current host observation, never a guessed ID.
        if isinstance(latest, dict) and isinstance(latest.get('session'), dict):
            return latest['session']['sessionId']
        sessions = latest.get('sessions', []) if isinstance(latest, dict) else []
        if len(sessions) != 1 or not sessions[0].get('sessionId'):
            raise ValueError('Observe one exact managed host session before controlling it, or name it: sessionId="..." from host.sessions()')
        return sessions[0]['sessionId']

    def contracts(name):
        exact = protocol.resolve_name(name)
        schema = gateway.native._specs[exact].input_schema
        authored = protocol.contracts.get(exact,{})
        action = authored.get('action',{})
        result = {'checks_factory':lambda args:protocol._checks(exact,args),
                'default_goal':lambda args:protocol.default_goal(exact,args),
                'mutating_factory':lambda args:protocol._mutating(exact,args),
                'manual_layers':[binding['manual'] for binding in protocol.manual_actions.get(exact, [])],
                'manual_factory':lambda args, procedure=None, identity='':protocol.manual_use(exact,args,procedure=procedure,identity=identity),
                'manual_record':protocol.record_manual_use,
                'stale_factory':lambda args:protocol.stale_instructions(exact),
                'grant_factory':lambda args:protocol.grant_refusal(exact,args),
                'auto':{'sessionId':lambda args, latest:gateway.work_scope or 'unscoped'} if exact in {'neyvia.plan.update', 'skill.live.iterate'} else
                       {'sessionId': host_session} if exact in {'host.status', 'host.stop', 'host.inspect_preview', 'neyvia.gamedev.action'} else
                       {'sessionId': context_session} if exact.startswith('context.') else
                       # This chat's own history: the session is the chat itself (the fading-history header names it).
                       {'sessionId': lambda args, latest: gateway.work_scope or 'unscoped'} if exact in {'history.zoom', 'history.recall'} else {},
                # These act on the program or editor the caller names; the last one looked at is only for a call that names none.
                'targets':{'sessionId'} if exact in {'host.status', 'host.stop', 'host.inspect_preview', 'neyvia.gamedev.action'} else set(),
                'snapshot':lambda args:protocol._snapshot(exact,args),
                'after_snapshot':lambda args, before:protocol._snapshot(exact,args,previous=before,after=True),
                'window_selection':name.startswith('cua.') and 'window_id' in schema.get('properties',{}),
                # Unity ops name scene objects with "target" (e.g. "Helmet/visor"); those are never CL refs. Nor is a hill climb's score target.
                'literal_targets':exact in {'neyvia.pane.show', 'neyvia.gamedev.unity_change', 'neyvia.gamedev.action', 'neyvia.image.hillclimb', 'neyvia.perception.watch'},
                'impact':{'writes':action.get('effect',name),'undo':'files.undo()' if name in {'files.move','files.mkdir','files.trash'} else 'none','ask':'existing-gateway'},
                'refs':[key for key in ('target','window','element') if key in schema.get('properties',{})
                        and (key != 'element' or exact == 'neyvia.browser.action')
                        and not (exact in {'neyvia.pane.show', 'neyvia.image.hillclimb', 'neyvia.perception.watch'} and key == 'target')]}
        if exact == 'terminal.exec':
            from .terminal_receipts import observe, verified
            result['checks_factory'] = lambda args: [*protocol._checks(exact,args), {
                'name':'native-command-receipt','observer':True,
                'check':lambda args,value,before:verified(gateway,dispatched.get(exact),args,value)}]
            # The terminal effect observer needs the journal's request hash
            # and prior record set. Keep that snapshot; this check rereads the
            # dispatched native receipt independently.
            result['verified'] = True
        return result
    from .protocol import MANUAL_ALIASES
    host = HostContext(tools,dispatch,contracts=contracts,procedures=procedures,root=gateway.root,
                       task_root=getattr(gateway, 'work_root', gateway.root),index=index_lines(),procedure_aliases=MANUAL_ALIASES,
                       task_text=getattr(gateway, 'cl_task_text', None), readonly=lambda name, args: not protocol._mutating(protocol.resolve_name(name), args))
    host.task_id = getattr(gateway, 'cl_task_id', None)
    host.memory_context = getattr(gateway, 'memory_context', None)
    host.lesson_root = Path(getattr(gateway, 'task_goal_root', gateway.root))
    from ..ui_command_bus import bus_for
    from ..neyvia_awareness import board_list, overlaps
    from ..neyvia_impact import impact_enrichment, REPO
    bus = bus_for(gateway.root)
    cursors = {}
    def resources(name,args):
        paths = [str(args[key]) for key in ('path','from','to') if args.get(key)]
        if name.startswith('notes.'):
            folder = bus.get('notes:folder')
            if folder:
                paths.extend(str(Path(folder)/path) for path in list(paths) if not Path(path).is_absolute())
        return list(dict.fromkeys(paths))
    def awareness(name,args,*,after=False,result=None,paths=None):
        paths = resources(name,args)
        if not after:
            with bus.connect() as db:
                cursors[name] = db.execute('SELECT COALESCE(MAX(id),0) FROM events').fetchone()[0]
                approvals = [json.loads(r['value']) for r in db.execute("SELECT value FROM state WHERE key LIKE 'approval:%'").fetchall()]
            rows = []
            from ..chat_reading import shown  # these rows are told to the agent, and speak of other chats
            for claim in shown(gateway.root,'work.list',board_list(gateway.root,{'files':paths}).get('claims',[])) if paths else []:
                rows.append({'kind':'K','value':{'claim':host._put(claim,'c'), 'agent':claim['agent'],
                                                  'intent':claim.get('intent',''),'files':claim['files']}})
            for identity, session in bus.get('sessions',{}).items():
                folder = session.get('folder') or session.get('project')
                if folder and any(overlaps(str(folder),path) for path in paths):
                    session = shown(gateway.root,'sidebar.state',{'sessionId':identity,**session})
                    rows.append({'kind':'K','value':{'session':host._put(session,'h'),
                        'title':session.get('title','connected session'),'resource':str(folder)}})
            for approval in approvals:
                details = approval.get('details') or {}
                subjects = [str(details[k]) for k in ('path','from','to','folder') if isinstance(details,dict) and details.get(k)]
                if any(overlaps(a,b) for a in subjects for b in paths):
                    approval = shown(gateway.root,'attention.list',approval)
                    rows.append({'kind':'K','value':{'approval':approval.get('description','pending approval'),'resources':subjects}})
            # Read the existing T16 receipt files without constructing its native
            # service (which could start a driver or monitor).
            cua = gateway.root / '.neyvia' / 'cua'
            if name.startswith('cua.') and cua.is_dir():
                for filename in ('sessions.json','log.json'):
                    file = cua / filename
                    if file.exists():
                        data = shown(gateway.root,'cua.state',json.loads(file.read_text(encoding='utf-8')))
                        rows.append({'kind':'K','value':{'sharedLog':host._put(data,'h'),'source':'T16 '+filename}})
            return rows
        success = not (isinstance(result,dict) and result.get('ok') is False)
        events = bus.since(cursors.get(name,0))
        realized = resources(name,{**args, **({'path':result['path']} if isinstance(result,dict) and result.get('path') else {})}) if success else []
        if success and name == 'notes.pin':
            folder = bus.get('notes:folder')
            realized = [str(Path(folder)/'.neyvia-notes.json')] if folder else []
        mapped = []
        for path in realized:
            candidate = Path(path)
            candidate = candidate if candidate.is_absolute() else gateway.root/candidate
            try: mapped.append(candidate.resolve().relative_to(REPO).as_posix())
            except ValueError: pass
        # App data normally lives outside source control. Include the action's
        # real owning manual view to obtain current UI/handler/test dependencies
        # from the merged impact map without pretending its source was written.
        owner = protocol.contracts.get(protocol.resolve_name(name), {}).get('manual')
        manual_path = 'docs/manuals/'+owner+'.md' if owner else None
        if manual_path and (REPO/manual_path).is_file(): mapped.append(manual_path)
        mapped = list(dict.fromkeys(mapped))
        enrichment = impact_enrichment(mapped)
        undo = contracts(name)['impact']['undo']
        # Only what happened: a failed call that wrote nothing used to answer six empty fields.
        said = {'wrote':realized, 'events':list(dict.fromkeys(e['action'] for e in events if not e['action'].startswith('cl.'))),
                'undo':undo if success and undo != 'none' else '', 'impact':enrichment.get('files', [])}
        said = {key:value for key,value in said.items() if value}
        return [{'kind':'I','value':said}] if said else []
    host.awareness = awareness
    def manual_view(layer,level):
        if layer in {"3d","laya-3d"}:
            overview = protocol.manual_documents["forge"]["chapters"]["overview"]
            return "\n".join([line for line in protocol.host._signatures("forge").splitlines()
                               if any(s in line for s in ("shape_","model3d","clip_build","asset_review","forge.model(","build-solid","review-clip"))] +
                              ["M " + note for note in overview["guidance"] if note.startswith("Shape CL")])
        lines = protocol.host._signatures(layer).splitlines()
        if level == 1:
            from .examples import lines as examples
            rows = compact_help(layer, lines, {name: proc.get('summary') or '' for name, proc in protocol.host.procedures.items()},
                                {name for name, proc in protocol.host.procedures.items()
                                 if not proc['inputs'].get('properties') and not proc.get('choices')})
            actions = [line for line in rows if line.startswith('A ')]
            lines = ['E ' + line for line in examples(protocol.host, layer)]
            lines.append('M ! = changes something. help("' + layer + '", 2) adds what each procedure checks.' if actions else
                         'M help("' + layer + '", 2) adds what each procedure checks.')
            lines += actions + [line for line in rows if not line.startswith('A ')]
        owners = {('computer-use' if layer=='cua' else layer)} if ('computer-use' if layer=='cua' else layer) in protocol.manual_documents else set()
        owners.update(binding['manual'] for exact,bindings in protocol.manual_actions.items()
                      if host.layer(exact)==layer for binding in bindings)
        relevant = [line for owner in sorted(owners) for line in pitfalls.get('cua' if owner=='computer-use' else owner, [])]
        # A film review is an external-layer observer. The video action signatures
        # alone cannot tell a fresh model how to read an existing render.
        film = protocol.manual_documents.get("video", {}).get("chapters", {}).get("video", {}) if layer == "video" else {}
        if "film" in film.get("state", {}):
            from .manuals import _call
            observer = film["state"]["film"]
            lines.insert(0, "S video.film = " + _call(observer["tool"], observer["args"]))
            if level == 1:
                lines += ["M video " + json.dumps(line) for line in film["guidance"]
                          if observer["tool"].removeprefix("neyvia.") in line or "motion.edit" in line]
                relevant.sort(key=lambda line: "film path" not in line)
        if layer == "motion":
            chapter = protocol.manual_documents.get(layer, {}).get("chapters", {}).get(layer, {})
            if chapter.get("state"):
                lines.insert(0, "S motion.timeline = motion.inspect(project=project)")
                lines.extend("M motion " + json.dumps(note) for note in chapter["guidance"])
        if level == 1 and layer == "perception":
            image = protocol.manual_documents.get("perception", {}).get("chapters", {}).get("image", {})
            lines += ["M perception " + json.dumps(row) for row in image.get("guidance", [])
                      if "compareTo" in row]
        if layer == "perception" and level == 1:
            chapter = protocol.manual_documents.get(layer, {}).get("chapters", {}).get("audio", {})
            lines += ["M perception " + json.dumps(line) for line in chapter.get("guidance", [])]
        model_chapter = {'perception': 'model', 'game-dev': 'bridges', 'forge': 'overview'}.get(layer)
        if level == 1 and model_chapter:
            chapter = protocol.manual_documents.get(layer, {}).get('chapters', {}).get(model_chapter, {})
            lines += ['M ' + layer + ' ' + json.dumps(note) for note in chapter.get('guidance', [])
                      if 'perception.observe(layer="model"' in note]
        lines += relevant[:3] if level == 1 else relevant
        lines += learned_lines(layer)
        if level == 2:
            for owner in sorted(owners):
                for chapter in protocol.manual_documents[owner]['chapters'].values():
                    lines.extend('F '+line for line in chapter['frontier'])
                    lines.extend('M '+owner+' '+json.dumps(line) for line in chapter['guidance'])
        return '\n'.join(lines)
    host.manual_view = manual_view
    return host
