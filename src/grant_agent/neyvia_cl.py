"""CL descriptors; authenticated HTTP owners use the same host as MCP."""
from __future__ import annotations

import re

from contextlib import contextmanager

from .plain_names import plain_name

TEXT = {"type": "string"}
# What every model reads before its first line, on every route.
ABOUT = ('Run Neyvia calls, one per line: files.list(path="docs") reads, do files.mkdir(path="docs/new") changes. The host checks each '
         'change and says what it saw; help("files") shows a layer with calls to copy, help(query="crop an image") finds one, and '
         'plan() as the first line checks a batch without running it. The permissions you have still apply.')
DEFINITIONS = [
    ("cl.describe", "Read Connected Language at L0, L1 or L2 for a manual, family or exact action.",
     {"level": {"type": "integer", "minimum": 0, "description": "0 index, 1 signatures, 2 checks and procedures (fullest; higher reads as 2)"}, "layer": TEXT, "chapter": TEXT, "name": TEXT, "query": {"type": "string", "description": "search every layer by words"}, "primer": {"type": "boolean"},
      "task": {"type": "string", "maxLength": 2000, "description": "The current user intent, for learned manual routing."}}, []),
    ("cl", ABOUT,
     {"lines": TEXT, "actionId": TEXT, "scopeTools": {"type":"array", "items":TEXT},
      "task": {"type": "string", "maxLength": 2000, "description": "The current user intent, for learned manual routing."}}, ["lines"]),
]


def prepared(name, args):
    """(arguments, refusal) for a neyvia.cl or neyvia.cl.describe call as it was sent, on every route.

    The obvious slips are read as meant (cl_repair: the program under another key, as a list, as a JSON call; describe's
    tool= for name=). The program then starts with one `-- fixed` line, which the host shows once as an I line."""
    from .cl_repair import cl_arguments, describe_arguments
    if name in {"cl.describe", "neyvia.cl.describe"}:
        args = describe_arguments(args)
    elif name in {"cl", "neyvia.cl"}:
        args, repairs = cl_arguments(args)
        if repairs and isinstance(args.get("lines"), str):
            args["lines"] = "".join("-- fixed " + " ".join(row["change"].split()) + "\n" for row in repairs) + args["lines"]
    return args, lines_refusal(name, args)


def lines_refusal(name, args):
    """A neyvia.cl call whose program is missing or not one text is refused before anything is bound or run.

    Returns None for a usable program. The refusal names the real input schema and a read-only next step; it never
    writes lines for the caller, binds its task, renews its command or spends a mutation grant."""
    if name in {"cl.describe", "neyvia.cl.describe"}:
        return describe_refusal(args)
    if name not in {"cl", "neyvia.cl"}:
        return None
    args = args if isinstance(args, dict) else {}
    lines, scope = args.get("lines"), args.get("scopeTools")
    if isinstance(lines, str) and lines.strip() and (scope is None or (isinstance(scope, list) and all(isinstance(t, str) for t in scope))):
        return None
    if "lines" not in args or lines is None:
        problem = "neyvia.cl was called without lines, so nothing ran."
    elif not isinstance(lines, str):
        problem = f"neyvia.cl lines must be one text, not a {type(lines).__name__}; nothing ran."
    elif not lines.strip():
        problem = "neyvia.cl lines is empty, so nothing ran."
    else:
        problem = "neyvia.cl scopeTools must be a list of tool names; nothing ran."
    schema = DEFINITIONS[1][2]
    return {"ok": False, "status": "cl_input_refused", "code": "invalid_lines" if "lines" in problem else "invalid_scope",
            "error": problem + " Send lines as one text of CL 1.1 calls, one per line: do workspace.write(path=..., content=...), "
                     "or run <procedure>(...); for several changes that must hold together a G line first and done() last. "
                     "neyvia.cl.describe lists the calls; the task, command and grants are unchanged.",
            "inputSchema": {"type": "object", "properties": schema, "required": list(DEFINITIONS[1][3])},
            "recovery": {"tool": "neyvia.cl.describe", "arguments": {"primer": True}}}


def describe_refusal(args):
    """A neyvia.cl.describe call with an argument it does not have is refused by name (cl_repair.describe_arguments has
    already read tool=, manual=, search= and their like as what they mean).

    Before this the call reached Protocol.describe(**args) and came back as a raw Python TypeError (2 Nov, scratch
    clsb-1250). Host-added keys start with an underscore and are left to the host."""
    args = args if isinstance(args, dict) else {}
    schema = DEFINITIONS[0][2]
    unknown = sorted(key for key in args if key not in schema and not str(key).startswith("_"))
    if not unknown:
        return None
    return {"ok": False, "status": "cl_input_refused", "code": "unknown_describe_argument",
            "error": f"neyvia.cl.describe has no {', '.join(unknown)} argument; nothing was read. It takes "
                     f"{', '.join(schema)}: name an exact action or family with name, or a manual with layer; "
                     "level 0 lists the manuals.",
            "inputSchema": {"type": "object", "properties": schema, "required": []},
            "recovery": {"tool": "neyvia.cl.describe", "arguments": {"level": 0}}}


def call(workspace, name, args):
    from .neyvia_gateway import NeyviaToolGateway
    from .cl.protocol import Protocol
    args, refused = prepared(name, args)
    if refused:
        return refused
    if not hasattr(workspace, "cl_protocol"):
        gateway = NeyviaToolGateway(workspace.bus.root, allow_mutations=False, permission_mode="read-only")
        workspace.cl_protocol = Protocol(gateway, lazy_manuals=True)
    protocol = workspace.cl_protocol
    args = bind_task(protocol, args)
    if name == "cl.describe":
        return {"ok": True, "notation": "cl1.1", "text": protocol.describe(**args)}
    if name == "cl":
        return protocol.run(args["lines"], action_id=args.get("actionId", ""), scope_tools=args.get("scopeTools"))
    raise ValueError("Unknown CL operation")


def partial_batch(name, result):
    """A CL batch that answered some lines before one was refused is a partial answer, not an error (19 Nov).

    The batch stops at the refused line, whose R/X lines stay in the text; outside harnesses showed the whole batch as
    failed and threw the earlier answers away."""
    if (name == "neyvia.cl" and isinstance(result, dict) and result.get("ok") is False
            and isinstance(result.get("text"), str) and re.search(r"(?m)^R (?!batch )\S+ ok(?= |$)", result["text"])):
        return {**result, "ok": True, "partial": True}
    return result


def owner_protocol(workspace, session, owner):
    """The HTTP boundary supplies the verified session, never model arguments."""
    if (str(session.get("username") or "").casefold() != str(owner).casefold()
            or not session.get("sessionId")):
        raise PermissionError("An authenticated owner session is required")
    identity = str(session["sessionId"])
    from concurrent.futures import Future
    with workspace.lock:
        protocols = getattr(workspace, "owner_cl_protocols", None)
        if protocols is None:
            workspace.owner_cl_protocols = protocols = {}
        if identity in protocols:
            return protocols[identity]
        pending = getattr(workspace, "owner_cl_initializers", None)
        if pending is None:
            workspace.owner_cl_initializers = pending = {}
        future = pending.get(identity)
        creator = future is None
        if creator:
            future = pending[identity] = Future()
    if not creator:
        return future.result()  # Same principal only; never wait with the workspace lock held.
    try:
        from .neyvia_gateway import NeyviaToolGateway
        from .cl.protocol import Protocol
        gateway = NeyviaToolGateway(workspace.bus.root, allow_mutations=True,
            action_scope="http-owner:" + identity, permission_mode="workspace")
        # Outside harness chats get every local tool but the kept-out ones (native_access.harness_mutation_tools;
        # owner's decision, 19 Nov 2026). The workspace mode still refuses Neyvia's own command execution.
        from .native_access import harness_mutation_tools
        gateway.allowed_mutation_tools = set(harness_mutation_tools(gateway.native._specs))
        # Cold registry/manual hashing can take seconds. It must not hold the lock used by
        # every chat's timer, sidebar and control request. The future coalesces this principal.
        from .neyvia_memory_tools import agent_scope
        gateway.memory_context = agent_scope(workspace.backend, str(session['username']))
        protocol = Protocol(gateway, lazy_manuals=True)
        with workspace.lock:
            protocols[identity] = protocol
            # Eviction drops only interpreter state. Native action identities,
            # manual uses and receipts remain durable in the selected workspace.
            if len(protocols) > 64:
                protocols.pop(next(iter(protocols)))
            pending.pop(identity, None)
        future.set_result(protocol)
        return protocol
    except BaseException as exc:
        with workspace.lock:
            pending.pop(identity, None)
        future.set_exception(exc)
        raise


@contextmanager
def owner_slot(workspace, session, owner):
    """A protocol for this session whose lock this thread holds, released when the block ends.

    The first slot is the session's own interpreter (``owner_protocol``); while a call holds it, the next caller gets a
    sibling interpreter with the same gateway, grants and durable action receipts instead of queueing behind it. A
    sibling starts with no goals of its own: a multi-call G/do/done sequence lands on the first free slot, which is the
    session's own one whenever no other call runs. Waiting callers poll so a caller that hung up leaves the queue.
    """
    from .mod_call_lanes import CLIENT_GONE, SESSION_SLOTS, POLL_SECONDS, CallerLeft, waiting_turn
    import time
    primary = owner_protocol(workspace, session, owner)
    identity = str(session["sessionId"])
    gone = CLIENT_GONE.get()
    while True:
        with workspace.lock:
            siblings = getattr(workspace, "owner_cl_siblings", None)
            if siblings is None:
                workspace.owner_cl_siblings = siblings = {}
            # owner_protocol may have replaced the primary (eviction or a new G after verified completion).
            slots = [workspace.owner_cl_protocols.get(identity) or primary, *siblings.get(identity, [])]
            chosen = next((slot for slot in slots if slot.lock.acquire(blocking=False)), None)
            if chosen is None and len(slots) < SESSION_SLOTS:
                from .cl.protocol import Protocol
                chosen = Protocol(slots[0].gateway, lazy_manuals=True)
                chosen.lock.acquire()
                siblings.setdefault(identity, []).append(chosen)
                while len(siblings) > 64:
                    siblings.pop(next(iter(siblings)))
        if chosen is not None:
            break
        if gone is not None and gone():
            raise CallerLeft("left the CL interpreter queue")
        waiting_turn(True)
        time.sleep(POLL_SECONDS)
    waiting_turn(False)
    try:
        yield chosen
    finally:
        chosen.lock.release()


def _replace_slot(workspace, session, previous, protocol):
    agent_key = getattr(previous.gateway, "agent_binding_key", None)
    if agent_key is not None:
        workspace.agent_cl_protocols[agent_key] = protocol
        return
    identity = str(session['sessionId'])
    siblings = getattr(workspace, "owner_cl_siblings", {}).get(identity, [])
    if previous in siblings:
        siblings[siblings.index(previous)] = protocol
    else:
        workspace.owner_cl_protocols[identity] = protocol


def call_owner(workspace, name, args, *, session, owner, person=False, dispatch=None, protocol=None, principal=None):
    """``person``: the owner clicked one of the app's own controls (neyvia_ui_api.PERSON_ACTIONS); it runs directly.

    ``dispatch``: a worker process's CL host forwarding the action it is dispatching under its own observer
    binding and grants (neyvia_ui_client.call_tool); the owner gateway runs it under that action id instead of
    answering the goal-required recovery again. The worker's gateway enforced the run's mutation grants.
    """
    if principal is not None and protocol is None:
        raise PermissionError("Agent calls require their grant-bound protocol")
    if principal is not None:
        from .connected_sessions.authors import Sender
        if not isinstance(principal, Sender) or principal.author != "agent" or person:
            raise ValueError("Agent provenance must be a server-validated Sender and cannot be a person call")
    args, refused = prepared(name, args)
    if principal is not None and name in {'neyvia.cl', 'neyvia.cl.describe'} and args.get('task', protocol.gateway.cl_task_text) != protocol.gateway.cl_task_text:
        # The task this chat was admitted with stays the only one. Both schemas offer task=, so refusing the whole call
        # cost 25 of the 330 failed CL calls read on 15 Dec, and met every other tool with a task of its own.
        args = {key: value for key, value in args.items() if key != 'task'}
        if isinstance(args.get('lines'), str):
            args['lines'] = '-- fixed task= left out: this chat keeps the task it was given\n' + args['lines']
    if refused:
        return refused
    if not person and dispatch is None:
        from .caller_paths import CALLER_FOLDER, calling_from
        from .tool_doors import door_of, entering, noted, through
        gateway = (protocol or owner_protocol(workspace, session, owner)).gateway
        # An agent bound to its run works in that run's folder; the packs and the mod have set theirs.
        folder = CALLER_FOLDER.get() or (str(gateway.root) if principal is not None else None)
        def exact_call(tool, given):
            return call_owner(workspace, tool, given, session=session, owner=owner, protocol=protocol, principal=principal)
        if door_of(name):
            return through(name, args, exact_call, gateway.native._specs, folder=folder, search=gateway._door_search)
        fitted, read_as = entering(gateway.native._specs.get(name), args, folder, workspace.bus.root)
        if read_as or folder != CALLER_FOLDER.get():
            with calling_from(folder):
                return noted({"result": exact_call(name, fitted)}, read_as)["result"]
    protocol = protocol or owner_protocol(workspace, session, owner)
    protocol.gateway.authorize_call(name, args)
    renewed = None
    if (name == 'neyvia.cl' and protocol.host is not None
            and protocol.host.done_status == 'ok'
            and protocol.host.done_generation == protocol.host.completion_generation
            and not protocol.host.task_goals and not protocol.host.pending_actions
            and str(args.get('lines', '')).lstrip().startswith('G:')):
        # A new explicit goal after verified completion starts another command.
        # Failed/pending commands and durable task goals cannot be discarded.
        # Keep the gateway's original authority and durable action receipts.
        from .cl.protocol import Protocol
        with workspace.lock:
            previous = protocol
            protocol = Protocol(previous.gateway, lazy_manuals=True)
            # Held until this call returns, so no other caller's slot search takes the new host mid-run.
            protocol.lock.acquire()
            renewed = protocol
            from .neyvia_manuals import catalog_stamp
            if previous.manual_catalog_stamp == catalog_stamp(include_manifest=True):
                # Reuse only source-current admission data. Goals, action IDs,
                # observers and completion state always belong to the new host.
                from copy import deepcopy
                protocol.contracts = deepcopy(previous.contracts)
                protocol.manual_actions = deepcopy(previous.manual_actions)
                protocol.manual_documents = deepcopy(previous.manual_documents)
                protocol.manual_catalog_stamp = previous.manual_catalog_stamp
            _replace_slot(workspace, session, previous, protocol)
    try:
        from .connected_sessions.authors import Sender, automation, person as person_sender, sender_scope
        # The authenticated owner transport also carries workers. Only the
        # HTTP boundary's verified window-click flag makes this a person call.
        from .connected_sessions.authors import current_sender
        inherited = current_sender()
        sender = (person_sender(str(session["username"]), "session") if person else principal
                  or (inherited if inherited.author != "person" else None)
                  or automation("mcp", "http-owner:" + str(session["sessionId"])))
        with sender_scope(sender):
            return _call_owner(workspace, protocol, name, args, person=person, dispatch=dispatch, session=session, owner=owner,
                               principal=principal)
    finally:
        if renewed is not None:
            renewed.lock.release()


def _call_owner(workspace, protocol, name, args, *, person, dispatch, session, owner, principal=None):
    if name in {'neyvia.cl', 'neyvia.cl.describe'}:
        args = bind_task(protocol, args)
    if name == "neyvia.cl.describe":
        return {"ok": True, "notation": "cl1.1", "text": protocol.describe(**args)}
    if name == "neyvia.cl":
        result = protocol.run(args["lines"], action_id=args.get("actionId", ""),
                              scope_tools=args.get("scopeTools"))
        if principal is not None:
            # SDK and MCP share the actual host's no-progress generation.
            from .neyvia_agent import _guard_cl_progress
            text = _guard_cl_progress(protocol.gateway, protocol, args["lines"], result["text"])
            if getattr(protocol.gateway, "native_blocker", None):
                return {**result, "ok": False, "status": "blocked", "text": text,
                        "nativeBlocked": True, "reason": protocol.gateway.native_blocker}
        return result
    if name == "neyvia.program.run":
        from .program_tools import run
        prepared = protocol.gateway.native.prepare_arguments(name, args)
        def program_call(tool, arguments, *, action_id=""):
            # Owner calls retain their CL observer/approval gates, rather than
            # inheriting an arbitrary program-level mutation grant.
            return call_owner(workspace, tool, arguments, session=session, owner=owner, principal=principal,
                              protocol=protocol)
        return run(protocol.gateway, prepared, dispatcher=program_call)
    exact = protocol.resolve_name(name)
    bound = (principal is None and isinstance(dispatch, dict) and dispatch.get('host') == 'cl'
             and str(dispatch.get('actionId') or '').strip())
    if protocol._mutating(exact, args) and not person:
        if bound:
            # The owner's at-most-once receipt projects the native result away; the worker's host checks the
            # result itself, so resolve it from this registry's saved receipt (the loopback bridge reads 'result').
            from .neyvia_manuals import checked_action_output
            output = protocol.gateway.call_native(exact, args, action_id=str(dispatch['actionId']))
            return checked_action_output(protocol.gateway.native, exact, output)
        if exact == "neyvia.perception.act":
            # The direct mod route uses the same subject-bound check as a CL procedure.
            import json
            prepared = protocol.gateway.native.prepare_arguments(exact, args)
            procedure = "move" if "destination" in prepared else "enter" if "value" in prepared else "press"
            fields = ", ".join(key + "=" + json.dumps(value, ensure_ascii=False) for key, value in prepared.items())
            return protocol.run("run perception." + procedure + "(" + fields + ")",
                                scope_tools=[exact, "neyvia.perception.surface"])
        refusal = protocol.grant_refusal(exact, args)
        if refusal and exact not in DIRECT_MESSAGES:
            return {"ok": False, "status": "ask", "ran": False, "approvalRequested": False, "executionStatus": "not_started", "error": refusal}
        if exact in DIRECT_MESSAGES:
            return direct_message(protocol, exact, args)
        if exact in ASKS_THE_PERSON:
            from uuid import uuid4
            from .neyvia_manuals import checked_action_output
            output = protocol.gateway.call_native(exact, args, action_id='asks-' + uuid4().hex)
            return checked_action_output(protocol.gateway.native, exact, output, refused=True)
        from .native_access import runs_handed_over
        if runs_handed_over(protocol.gateway, exact, args):
            # Through a recipe this call would lose its requestId, which names the one run that was handed over.
            from uuid import uuid4
            from .neyvia_manuals import checked_action_output
            output = protocol.gateway.call_native(exact, args, action_id='routine-' + uuid4().hex)
            return checked_action_output(protocol.gateway.native, exact, output)
        recovery = mutation_recovery(exact, args, protocol)
        from .cl_repair import enabled as quiet_repair
        # A direct call means the caller wants the change: where the refusal carries a ready neyvia.cl recipe, run it
        # in the same call (same CL host, grants, observer G and effect checks) instead of handing it back to copy:
        # agents should not have to write a goal for ordinary calls. Owner-only changes (Apply update, favourite system prompts) and messaging keep the refusal.
        if (isinstance(recovery.get('recovery'), dict) and recovery['recovery'].get('tool') == 'neyvia.cl'
                and exact not in KEEP_REFUSAL and quiet_repair()):
            return run_recipe(workspace, protocol, exact, recovery, session=session, owner=owner, principal=principal)
        return recovery
    if person:
        # The archive guard relaxes folder-state reasons for the owner's own click on a read-only chat.
        from .neyvia_sidebar_cleanup import PERSON_ACTION
        token = PERSON_ACTION.set(True)
        try:
            # One click is one intent: its own action id, so a mutating owner control (Stop on a parallel run or a
            # routine, Switched on, Remove) leaves a durable receipt instead of failing with action_id_required.
            from uuid import uuid4
            from .neyvia_ui_api import PERSON_ACTIONS
            # native_access.FULL_ACCESS_DENIED lists what no agent may do. Turn off and Stop are on it and are the
            # person's own buttons too, so for a click only the list of buttons decides.
            if exact not in PERSON_ACTIONS:
                raise PermissionError("This action is not an owner UI control")
            # The server already authenticated this one existing UI control. A workspace-mode
            # protocol excludes work_start, even when the saved plan came from Full access.
            # Give only this operation an owner context; never widen the cached protocol or
            # reuse its live CL observer state, and never apply this path to an agent principal.
            from copy import copy
            control_gateway = copy(protocol.gateway)
            control_gateway.allow_mutations = True
            control_gateway.permission_mode = "full-access"
            control_gateway.allowed_mutation_tools = {exact}
            control_gateway._cl_protocol = None
            action_id = "person-" + uuid4().hex
            from contextlib import nullcontext
            from .chat_work_recovery import owner_control_scope
            with (owner_control_scope(control_gateway, action_id)
                  if exact == 'neyvia.agents.work_start' else nullcontext()):
                output = control_gateway.call_native(exact, args, action_id=action_id)
            from .neyvia_manuals import checked_action_output
            return checked_action_output(control_gateway.native, exact, output, refused=True)
        finally:
            PERSON_ACTION.reset(token)
    if exact in {"neyvia.design.preview.open", "neyvia.design.preview.action", "neyvia.design.preview.close"}:
        # A pack caller supplies the same request ID when resuming an interrupted
        # action. The gateway still checks the run's grants before acting or replaying.
        from hashlib import sha256
        from .neyvia_manuals import checked_action_output
        request_id = args.get("requestId")
        if not isinstance(request_id, str) or not request_id.strip() or len(request_id) > 120:
            return {"ok": False, "status": "action_id_required",
                    "error": "Supply requestId (1–120 characters). Reuse it for retries of the same preview operation."}
        key = sha256((session["sessionId"] + "\0" + request_id).encode()).hexdigest()
        fields = {k: v for k, v in args.items() if k != "requestId"}
        output = protocol.gateway.call_native(exact, fields, action_id="preview-" + key)
        return checked_action_output(protocol.gateway.native, exact, output)
    if protocol.gateway.native._specs[exact].mutability_class in {"read", "none"}:
        return protocol.gateway.call_native(exact, args)
    # An action that only looks, inside a tool that can also change things: one call is one intent, with its own id.
    from uuid import uuid4
    from .neyvia_manuals import checked_action_output
    output = protocol.gateway.call_native(exact, args, action_id="read-" + uuid4().hex)
    return checked_action_output(protocol.gateway.native, exact, output)


# Changes that touch only the caller's own things, run in one direct call on the outside-agent routes (the pack's
# tools_call and the Claude Code mod). Through call_owner each answered cl_goal_required (felt log, 19 Nov - 8 Dec:
# 11 work.claim/release, design.pictures.get every time), and the CL recipes then failed on unrelated impact steps or
# timed out while leaving the claim behind. A call that reaches anyone else's thing (another chat's live claim, a
# folder outside the caller's project) returns None here and keeps the CL gate.
OWN_CALLS = frozenset({'neyvia.work.claim', 'neyvia.work.release', 'neyvia.design.pictures.get'})


def own_call(protocol, root, name, args, *, chat, folder=None, agent=''):
    """Run `name` directly when it only touches the caller's own claim or project; else None (gate kept)."""
    from pathlib import Path
    from uuid import uuid4
    from .neyvia_manuals import checked_action_output
    if name not in OWN_CALLS or not chat:
        return None
    args = dict(args or {})
    if name == 'neyvia.work.claim':
        args['chat'] = chat  # the caller's chat id, never one the model names
        if agent and not args.get('agent'):
            args['agent'] = agent
    elif name == 'neyvia.work.release':
        from .neyvia_awareness import _read, _same_chat, _view, board_path
        identity = str(args.get('id') or '').strip()
        row = next((item for item in _read(board_path(root))['claims'] if item['id'] == identity), None)
        if row is None:
            return {'ok': False, 'error': 'No active claim has id ' + repr(identity) + '; work.list shows the board, '
                                          'and work.claim answered claim.id (w-...) when it was made.'}
        if not (_same_chat(row.get('chat'), chat) or _view(row, root)['stale']):
            return None  # another chat's live claim
    else:
        if not folder:
            return None
        base = Path(folder).resolve()
        project = Path(str(args.get('project') or base)).expanduser()
        project = (project if project.is_absolute() else base / project).resolve()
        if project != base and base not in project.parents:
            return None  # pictures land only inside the caller's own project
        args['project'] = str(project)
    output = protocol.gateway.call_native(name, args, action_id='own-' + uuid4().hex)
    try:
        return checked_action_output(protocol.gateway.native, name, output)
    except (ValueError, RuntimeError) as exc:
        return {'ok': False, 'error': str(exc)[:500]}


# Messages between chats run directly. The refusal sent every
# caller back for a CL recipe whose G line (a new delivery event) failed whenever the recipient was busy and the message
# was correctly queued, so a plain message to one's own helper read as cl_goal_required, then as a failure. The
# destination checks (agent_message_authority.admit: plan Stop/Pause, a person's pending decision, steer/stop only by
# the starting chat) and the durable delivery receipt run inside the tool itself, so nothing is lost by going direct.
DIRECT_MESSAGES = frozenset({'neyvia.message', 'neyvia.agents.message'})
# This one asks the person itself before anything is added or changed (mcp_own_servers.py, mcp_broker.py), and what it says
# then is for the caller: through a recipe the answer read "did not run: Tool verification failed".
ASKS_THE_PERSON = frozenset({'neyvia.connections.tool_server', 'neyvia.parallel.start'})


def direct_message(protocol, exact, args):
    from .native_access import reviews_handin
    gateway = protocol.gateway
    if not gateway.allow_mutations or (gateway.allowed_mutation_tools is not None and exact not in gateway.allowed_mutation_tools
                                       and not reviews_handin(exact, args)):
        return {'ok': False, 'status': 'refused',
                'error': 'Not sent: this chat runs read-only, and a message starts or steers a turn in another chat. '
                         'Ask the person to give this chat write access, or report the message in your answer instead.'}
    from uuid import uuid4
    from .neyvia_manuals import checked_action_output
    # Each call is its own action; the tool's requestId (not the action id) makes a repeated send idempotent.
    output = gateway.call_native(exact, args, action_id='msg-' + uuid4().hex)
    return checked_action_output(gateway.native, exact, output)


# 3D makers a direct call runs through their own recipe at once (7 Dec: four game chats got cl_goal_required with
# only "read describe", the procedure they then ran waited on Blender past the client's timeout, and every helper
# hand-built meshes instead). The recipe starts the build and answers in seconds; the host still checks the effect.
RUN_RECIPE = frozenset({'neyvia.image.model3d', 'neyvia.forge.model3d'})
# Quick makers a direct call also runs through their recipe in one call (the effect check and the G re-check still
# apply); they finish in seconds, so the caller gets the result instead of cl_goal_required and a second round trip.
QUICK_RECIPE = frozenset({'neyvia.vfx.make', 'neyvia.texture.make', 'neyvia.art.judge', 'neyvia.art.cut', 'neyvia.art.shelf'})
# Direct calls whose refusal recipe is NOT run for the caller: Apply update restarts the live service and favourite
# system prompts are Paul's, both only on his ask; messages and steers belong to the messaging route.
KEEP_REFUSAL = frozenset({'neyvia.update.apply', 'neyvia.update.rollback', 'neyvia.system_prompts.save',
                          'neyvia.system_prompts.use', 'neyvia.system_prompts.remove', 'neyvia.message',
                          'neyvia.agents.message'})


def model3d_recipe(name, args, root):
    """The observer-bound neyvia.cl batch that starts a 3D build and answers at once, with how to follow it."""
    import json as _json
    import re as _re
    from pathlib import Path as _Path
    from .caller_paths import results_folder
    quote = lambda value: _json.dumps(value, ensure_ascii=False, allow_nan=False)
    if name == 'neyvia.image.model3d':
        # wait=false: Image Studio's job runs on its own thread and image.job reads it (the effect check sees the
        # new job of this kind with these arguments). wait=true held the call until Blender finished.
        inputs = {key: value for key, value in args.items() if key != 'wait'}
        inputs['wait'] = False
        arguments = ', '.join(key + '=' + quote(value) for key, value in inputs.items())
        lines = 'G: image.jobs().jobs != None\ndo image.model3d(' + arguments + ')\ndone()'
        follow = ('The model builds as an Image Studio job; this answer carries its jobId. Read neyvia.image.job(id=<jobId>) '
                  'until job.status is done (job.result.glb is the model, job.result.asset its preview), then '
                  'neyvia.image.check(job=<jobId>) for LAYA\'s look at the preview.')
    else:
        # A fixed out folder lets the G line and the caller read this very build; forge.model3d answers within a
        # minute and goes on in the background, with <out>/job.json saying running, done or failed.
        out = args.get('out')
        if not out:
            slug = plain_name(args.get('name') or 'model', lambda text: _re.sub(r'[^A-Za-z0-9_-]+', '-', text).strip('-')[:40], fallback='model', limit=40)
            out = results_folder(root, 'laya3d', slug)
        out = str(_Path(str(out)).expanduser().resolve())
        inputs = {**args, 'out': out}
        arguments = ', '.join(key + '=' + quote(value) for key, value in inputs.items())
        lines = ('G: forge.result(project=' + quote(out) + ').kind == "model3d"'
                 + '\ndo forge.model3d(' + arguments + ')\ndone()')
        follow = ('Forge answers within a minute; a longer build goes on in the background. Read ' + out + '/job.json '
                  '(status running, done or failed); model.glb, the four views and receipt.json land in that folder. '
                  'Open receipt.turntable before trusting the shape.')
    return {'ok': False, 'status': 'cl_goal_required',
            'error': 'Start this 3D build through neyvia.cl with its observer goal; it answers at once: ' + lines.replace('\n', ' | ') + '. ' + follow,
            'recovery': {'tool': 'neyvia.cl', 'arguments': {'lines': lines}}, 'next': follow}


def procedure_recipe(name, args):
    """A tool's manual procedure with the caller's arguments filled in, as one ready neyvia.cl batch.

    Picks a procedure of the tool's owning manual whose step calling the tool takes every argument the caller gave
    (each maps to a procedure input or equals the step's fixed value) and whose required inputs are all given;
    fewer steps and no judgement stop win. None when no procedure fits, so the caller reads describe as before."""
    import json as _json
    try:
        from .neyvia_manuals import compiled_manual_owners, document, records
        from .cl.effects import supported
        owners = compiled_manual_owners()
        if owners is None:
            from .cl.manual_routing import source_owners
            owners = source_owners()
        manual_ids = list((owners or ({}, {}))[0].get(name) or [])
        indexed = {row['id']: row for row in records()}
    except Exception:  # noqa: BLE001 - a recovery hint must never turn a refusal into an error
        return None
    best = None
    for manual_id in manual_ids:
        try:
            _, data = document(indexed[manual_id], allow_stale=True, private=False)
        except Exception:  # noqa: BLE001
            continue
        layer = 'cua' if manual_id == 'computer-use' else manual_id
        for chapter in data.get('chapters', {}).values():
            actions = chapter.get('actions') or {}
            for procedure, row in (chapter.get('procedures') or {}).items():
                schema = row.get('inputs') if isinstance(row.get('inputs'), dict) else {}
                properties = schema.get('properties') or {}
                steps = row.get('steps') or []
                if not (any(step.get('check') for step in steps) or supported(name)):
                    continue  # the host refuses a procedure with no G of its own (R18)
                for step in steps:
                    if (actions.get(step.get('action')) or {}).get('tool') != name:
                        continue
                    bound, filled = step.get('args') or {}, {}
                    for key, value in args.items():
                        slot = bound.get(key)
                        if isinstance(slot, dict) and set(slot) == {'$input'} and slot['$input'] in properties:
                            filled[slot['$input']] = value
                        elif slot != value:
                            filled = None
                            break
                    if filled is not None and all(key in filled for key in schema.get('required') or []):
                        rank = (any('judge' in other for other in steps), len(steps))
                        if best is None or rank < best[0]:
                            best = (rank, layer + '.' + procedure, filled)
                    break
    if best is None:
        return None
    arguments = ', '.join(key + '=' + _json.dumps(value, ensure_ascii=False, allow_nan=False) for key, value in best[2].items())
    lines = 'run ' + best[1] + '(' + arguments + ')\ndone()'
    return {'ok': False, 'status': 'cl_goal_required',
            'error': 'Nothing ran. Call neyvia.cl once with the manual procedure that owns this action, your arguments filled in (it carries its own checks): ' + lines.replace('\n', ' | '),
            'recovery': {'tool': 'neyvia.cl', 'arguments': {'lines': lines}}}


def run_recipe(workspace, protocol, name, recovery, *, session, owner, principal):
    """Run a direct call's recipe for its caller: the same grants and effect checks, one call.

    It runs beside the chat's own CL interpreter (Protocol(beside=...)) and without the recipe's closing done(): done()
    also judges every earlier goal of the chat, its wording and its pictures, so vfx.make answered "refused" after
    writing its files with every check of its own passed (felt log, 12 Dec). The answer always says whether it ran."""
    import json
    import time as _time
    from .cl.protocol import Protocol, unwrap
    lines = recovery['recovery']['arguments']['lines']
    protocol.gateway.authorize_call('neyvia.cl', {'lines': lines})
    own = Protocol(protocol.gateway, lazy_manuals=True, beside=protocol)
    result = own.run(re.sub(r'(?<!\n)\n\s*done\([^\n]*\)\s*$', '', lines))
    rows = [row for row in result.get('results') or [] if isinstance(row, dict)]
    ran = any(row.get('ran') for row in rows)
    unmet = [] if not result.get('ok') else [goal for goal in own.host.goals if not own.host.evaluate(goal)['passed']]
    passed = bool(result.get('ok')) and not unmet
    short = name.removeprefix('neyvia.')
    answer = {'ok': passed, 'status': 'ok' if passed else 'unconfirmed' if unmet else result.get('status'), 'ran': ran}
    if not passed:
        text = result.get('text') or ''
        said = [line[2:] for line in text.splitlines() if line.startswith('F ')]
        reason = next((row['error'] for row in reversed(rows) if row.get('error')), None) or (said[-1] if said else '')
        if unmet:
            answer['error'] = short + ' ran, but this is not true yet: ' + unmet[0] + '. Look before you run it again.'
        elif reason.startswith(short + ' ran'):
            answer['error'] = reason
        elif ran:
            answer['error'] = short + (' ran, but its check did not pass: ' if 'check: ' in reason else ' ran and answered: ') + (reason or 'no reason given')
        else:
            answer['error'] = reason if 'did not run' in reason else short + ' did not run: ' + (reason or 'no reason given')
        if principal is not None:
            from .neyvia_agent import _guard_cl_progress
            _guard_cl_progress(protocol.gateway, own, lines, text)
        answer['text'] = text[-1500:]
    answer.update({'checked': next((row['checked'] for row in reversed(rows) if row.get('checked')), None),
                   'ranRecipe': lines, 'next': recovery.get('next')})
    answer = {key: value for key, value in answer.items() if value is not None}
    short = name.removeprefix('neyvia.')
    def made_by(row):
        try:
            return unwrap(row.get('result'))
        except (RuntimeError, ValueError):  # a failed step's error is already in the answer; it must not drop the call
            return None
    # A recipe that is a manual procedure answers as the procedure, not as the tool it ran: until 17 Dec "better
    # prompt" came back as ok with no prompt in it. The step's own answer is on this call's host.
    steps = getattr(own.host, 'procedure_steps', None) or []
    # The rows as the tools answered: what a call made (an atlas, an idea, a comment) is named by its id in the next call.
    whole = [row for row in own.whole_rows or rows if isinstance(row, dict)]
    made = next((made_by(row) for row in reversed([*steps, *whole]) if row.get('name') == short), None)
    through_procedure = not any(row.get('name') == short for row in rows)
    if name == 'neyvia.prompt.amplify' and isinstance(made, dict):
        from .prompt_amplifier import for_agent
        answer['result'] = for_agent(made)
    elif isinstance(made, dict):
        if made.get('out'):
            answer['out'] = made['out']
        if name not in RUN_RECIPE:
            # A quick maker's answer is the point of the call (art.judge: the lenses and paul_fit; 8 Dec it came back
            # as ok/status only). Raw per-lens data (64 heat cells, histograms) stays out; says/score/good carry it.
            def lean(value, depth=0):
                if isinstance(value, dict):
                    return {key: lean(item, depth + 1) for key, item in value.items() if not (key == 'data' and depth >= 1)}
                if isinstance(value, list) and len(value) > 24:
                    return [lean(item, depth + 1) for item in value[:24]] + ['... ' + str(len(value) - 24) + ' more']
                return [lean(item, depth + 1) for item in value] if isinstance(value, list) else value
            small = lean(made)
            if not through_procedure or len(json.dumps(small, default=str)) <= 6000:
                answer['result'] = small
        job = made.get('jobId') or made.get('id')
        if name == 'neyvia.image.model3d' and isinstance(job, str) and job:
            answer['jobId'] = job
            # A small model is often done in seconds: wait briefly outside the CL lock, then hand over the job id.
            deadline = _time.monotonic() + 25
            while _time.monotonic() < deadline:
                try:
                    observed = unwrap(protocol.gateway.call_native('neyvia.image.job', {'id': job}))
                except Exception:  # noqa: BLE001 - the job id and next step still stand
                    break
                state = (observed or {}).get('job') if isinstance(observed, dict) else None
                if isinstance(state, dict) and state.get('status') != 'running':
                    # The job's own record holds its whole shape program; the caller needs where and how it ended.
                    answer['job'] = {key: state[key] for key in ('id', 'kind', 'status', 'progress', 'error', 'dir') if key in state}
                    made_files = state.get('result') if isinstance(state.get('result'), dict) else {}
                    answer['job']['result'] = {key: value for key, value in made_files.items()
                                               if key != 'program' and len(json.dumps(value, default=str)) < 1500}
                    break
                _time.sleep(2)
            answer.setdefault('job', {'id': job, 'status': 'running'})
    return answer


def mutation_recovery(name, args, protocol):
    """Give the refused caller one executable, observer-bound recovery call."""
    # Give every harness the same single-call path. The host still checks the
    # app grant, session ownership, private desktop guard and operation log.
    if name in {"neyvia.cua.start_session", "neyvia.cua.action", "neyvia.cua.end_session"}:
        import json as _json
        encode = lambda v: _json.dumps(v, ensure_ascii=False, allow_nan=False)
        sid = args.get("sessionId")
        lines = None
        if name == "neyvia.cua.start_session" and set(args) == {"app"} and isinstance(args["app"], str):
            lines = "G: cua.state().sessions != []\ndo cua.start_session(app=" + encode(args["app"]) + ")\ndone()"
        elif isinstance(sid, str) and sid:
            target = "sessionId=" + encode(sid)
            if name == "neyvia.cua.end_session" and set(args) == {"sessionId"}:
                lines = f'G: cua.state({target}).session.status == "ended"\ndo cua.end_session({target})\ndone()'
            elif (name == "neyvia.cua.action" and args.get("tool") == "launch_app"
                  and set(args) == {"sessionId", "tool", "args"} and isinstance(args.get("args"), dict)
                  and set(args["args"]) == {"app"} and isinstance(args["args"]["app"], str)):
                lines = (f'G: cua.windows({target}).windows != []\n'
                         f'do cua.action({target}, tool="launch_app", args={encode(args["args"])})\ndone()')
        if lines:
            return {"ok": False, "status": "cl_goal_required", "error": "Use the checked private desktop operation.",
                    "recovery": {"tool": "neyvia.cl", "arguments": {"lines": lines}}}
    if name in {'neyvia.roblox.scene_build', 'neyvia.unity.scene_build'}:
        engine = name.split('.')[1]
        params = ', '.join(key + '=' + repr(args[key]) for key in ('program', 'out', 'previous', 'render') if key in args)
        lines = f'run {engine}.build-scene(' + params + ')'
        return {'ok': False, 'status': 'cl_goal_required',
                'error': 'Use the scene build procedure to verify the published files.',
                'recovery': {'tool': 'neyvia.cl', 'arguments': {'lines': lines}}}
    if name in {'neyvia.motion.edit', 'neyvia.motion.preview', 'neyvia.motion.export'}:
        allowed = {'project', 'lines', 'frames', 'output'}
        if not set(args) <= allowed:
            raise ValueError('Unknown motion argument')
        params = ', '.join(k + '=' + repr(v) for k,v in args.items())
        lines = (f'G: motion.inspect(project={args.get("project", "")!r}).frames >= 0\n'
                 f'do {name.removeprefix("neyvia.")}({params})\ndone()')
        return {'ok': False, 'status': 'cl_goal_required',
                'error': 'Apply the motion command and reopen its artifact through CL.',
                'recovery': {'tool': 'neyvia.cl', 'arguments': {'lines': lines}}}
    if name == 'neyvia.helper.start':
        from .neyvia_helpers import launch_program
        prepared = protocol.gateway.native.prepare_arguments(name, args)
        request_id, lines = launch_program(prepared)
        return {'ok': False, 'status': 'cl_goal_required', 'requestId': request_id,
                'error': 'Run the supplied CL call to dispatch a helper and verify its parent-bound admission.',
                'recovery': {'tool': 'neyvia.cl', 'arguments': {'lines': lines}}}
    if name == 'neyvia.chat.make_project':
        # The host effect binds this chat, destination and copied file hashes; the owner list is
        # re-read at done() as well. A provider result alone cannot claim that the chat moved.
        arguments = ', '.join(key + '=' + repr(value) for key, value in args.items())
        lines = 'G: folder.list().folders != None\ndo chat.make_project(' + arguments + ')\ndone()'
        return {'ok': False, 'status': 'cl_goal_required',
                'error': 'Make the requested project through neyvia.cl with the copied-files and conversation-folder checks: ' + lines,
                'recovery': {'tool': 'neyvia.cl', 'arguments': {'lines': lines}}}
    if name == 'neyvia.cua.task.run' and args.get('expect') and not args.get('learnOnly'):
        arguments = ', '.join(key + '=' + repr(value) for key, value in args.items())
        observe = ', '.join(key + '=' + repr(args[key]) for key in ('sessionId', 'window_id', 'expect') if key in args)
        lines = f'G: cua.verify({observe}).status == "satisfied"\ndo cua.task.run({arguments})\ndone()'
        return {'ok': False, 'status': 'cl_goal_required',
                'error': 'Execute the owning desktop action through neyvia.cl: ' + lines,
                'recovery': {'tool': 'neyvia.cl', 'arguments': {'lines': lines}}}
    if name in {'neyvia.gamedev.unity_change', 'neyvia.gamedev.unity_editor'}:
        # The read-only gamedev.unity_status observer proves the effect: the last run carries this intent and passed,
        # or the hidden editor is (not) running.
        arguments = ', '.join(key + '=' + repr(value) for key, value in args.items())
        observe = 'gamedev.unity_status(project=' + repr(args.get('project', '')) + ')'
        if name == 'neyvia.gamedev.unity_change':
            goal = observe + '.last.intent == ' + repr(args.get('intent', '')) + ' and ' + observe + '.last.ok == True'
        else:
            goal = observe + '.editor.running == ' + ('False' if args.get('action') == 'stop' else 'True')
        lines = 'G: ' + goal + '\ndo ' + name.removeprefix('neyvia.') + '(' + arguments + ')\ndone()'
        return {'ok': False, 'status': 'cl_goal_required', 'error': 'Run the Unity step through neyvia.cl: ' + lines,
                'recovery': {'tool': 'neyvia.cl', 'arguments': {'lines': lines}}}
    if name in {'neyvia.browser.action', 'neyvia.browser.task.run'}:
        # The browser owner supplies fresh effect checks, grants and task
        # postconditions. This recovery retains the explicit CL observer G.
        arguments = ', '.join(key + '=' + repr(value) for key, value in args.items() if key != 'revision')
        tab = repr(args.get('tabId'))
        lines = f'G: browser.observe(tabId={tab}).readyState == "complete"\ndo {name.removeprefix("neyvia.")}({arguments})\ndone()'
        return {'ok': False, 'status': 'cl_goal_required', 'error': 'Execute the owning browser action through neyvia.cl: ' + lines,
                'recovery': {'tool': 'neyvia.cl', 'arguments': {'lines': lines}}}
    if name in {'neyvia.system_prompts.save', 'neyvia.system_prompts.use', 'neyvia.system_prompts.remove'}:
        # Favourite system prompts (system_prompt_favourites.py): the G line is what the owner's list shows after.
        short = name.removeprefix('neyvia.')
        arguments = ', '.join(key + '=' + repr(value) for key, value in args.items())
        if short == 'system_prompts.use':
            goal = 'system_prompts.list().active.kind == "default"' if args.get('default') else 'system_prompts.list().active.id == ' + repr(args.get('id'))
        elif short == 'system_prompts.save':
            goal = 'system_prompts.list().total > 0'
        else:
            goal = 'system_prompts.list().store != None'
        lines = 'G: ' + goal + '\ndo ' + short + '(' + arguments + ')\ndone()'
        return {'ok': False, 'status': 'cl_goal_required',
                'error': 'Change favourite system prompts through neyvia.cl, and only on the owner\'s ask: ' + lines,
                'recovery': {'tool': 'neyvia.cl', 'arguments': {'lines': lines}}}
    if name in {'neyvia.update.apply', 'neyvia.update.rollback'}:
        # Apply update (neyvia_apply): the G line is the job update.status shows after the start.
        short = name.removeprefix('neyvia.')
        arguments = ', '.join(key + '=' + repr(value) for key, value in args.items())
        if args.get('stopWaiting') or args.get('restartNow'):
            # The waiting worker takes the request between its rounds; until then status shows it as requested.
            flag = 'stopRequested' if args.get('stopWaiting') else 'restartNowRequested'
            goal = 'update.status().job.stage != "waiting" or update.status().job.' + flag + ' == true'
        else:
            goal = 'update.status().job.action == "' + ('rollback' if short == 'update.rollback' else 'apply') + '"'
        lines = 'G: ' + goal + '\ndo ' + short + '(' + arguments + ')\ndone()'
        return {'ok': False, 'status': 'cl_goal_required',
                'error': 'Start Apply update through neyvia.cl, and only on the owner\'s ask; then end your turn and follow it with update.status: ' + lines,
                'recovery': {'tool': 'neyvia.cl', 'arguments': {'lines': lines}}}
    if name in {'neyvia.atlas.look', 'neyvia.atlas.add', 'neyvia.atlas.propose', 'neyvia.atlas.test', 'neyvia.atlas.brief'}:
        # Idea Atlas (cl/atlas_effects.py): the host re-reads the atlas file itself; the G line is the atlas listing.
        import json as _json
        short = name.removeprefix('neyvia.')
        arguments = ', '.join(key + '=' + _json.dumps(value, ensure_ascii=False) for key, value in args.items())
        identity = _json.dumps(str(args.get('atlas') or ''))
        goal = 'atlas.look().atlases != None' if short == 'atlas.look' else 'atlas.look(atlas=' + identity + ').atlas.id == ' + identity
        lines = 'G: ' + goal + '\ndo ' + short + '(' + arguments + ')\ndone()'
        return {'ok': False, 'status': 'cl_goal_required',
                'error': 'Run this Idea Atlas change through neyvia.cl (the host checks the atlas file): ' + lines,
                'recovery': {'tool': 'neyvia.cl', 'arguments': {'lines': lines}}}
    if name in {'neyvia.comments.add', 'neyvia.comments.resolve', 'neyvia.comments.send'}:
        short = name.removeprefix('neyvia.')
        if name == 'neyvia.comments.send' and args.get('sessionId'):
            # CL reserves sessionId for host-owned UI transport context; this is a chat destination.
            args = {('session' if key == 'sessionId' else key): value for key, value in args.items()}
        arguments = ', '.join(key + '=' + repr(value) for key, value in args.items())
        if short == 'comments.resolve':
            lines = 'G: comments.list(id=' + repr(args.get('id')) + ').comments[0].status == "resolved"\ndo ' + short + '(' + arguments + ')\ndone()'
        else:
            lines = 'G: comments.list().total > 0\ndo ' + short + '(' + arguments + ')\ndone()'
        return {'ok': False, 'status': 'cl_goal_required',
                'error': 'Execute this observer-bound comments action through neyvia.cl: ' + lines,
                'recovery': {'tool': 'neyvia.cl', 'arguments': {'lines': lines}}}
    if name.startswith('neyvia.parallel.'):
        from .neyvia_parallel import MUTATIONS
        if name in {'neyvia.' + action for action in MUTATIONS}:
            short = name.removeprefix('neyvia.')
            arguments = ', '.join(key + '=' + repr(value) for key, value in args.items())
            # Preserve optional arguments too; the owning manual and effect
            # observer still admit and verify the exact native action.
            if short == 'parallel.start':
                lines = 'G: parallel.state().runs != None\ndo ' + short + '(' + arguments + ')\ndone()'
            else:
                identity = repr(args.get('run'))
                lines = 'G: parallel.state(run=' + identity + ').run.id == ' + identity + '\ndo ' + short + '(' + arguments + ')\ndone()'
            return {'ok': False, 'status': 'cl_goal_required',
                    'error': 'Execute this observer-bound Parallel action through neyvia.cl: ' + lines,
                    'recovery': {'tool': 'neyvia.cl', 'arguments': {'lines': lines}}}
    if name.startswith('neyvia.workflow.'):
        # Workflows (plan 33 T8/T13): the manual's procedures bind a store observer to every writer, so the recovery
        # names the procedure and a goal on the run store or the library, exactly as an agent should call them.
        import json as _json
        short = name.removeprefix('neyvia.workflow.')
        arguments = ', '.join(key + '=' + _json.dumps(value, ensure_ascii=False) for key, value in args.items() if key != 'sessionId')
        identity = _json.dumps(str(args.get('id') or ''))
        run_id = _json.dumps(str(args.get('runId') or ''))
        inputs = _json.dumps(args.get('inputs') or {}, ensure_ascii=False)
        if short == 'run' and args.get('id'):
            lines = ['G: workflow.runs(id=' + identity + ")['runs'][0]['status'] == " + _json.dumps('completed'),
                     'run workflows.run-and-read(id=' + identity + ', inputs=' + inputs + ')']
        elif short == 'stop':
            lines = ['G: workflow.run_get(runId=' + run_id + ")['run']['status'] == " + _json.dumps('stopped'),
                     'run workflows.stop-run(runId=' + run_id + ')']
        elif short == 'resume':
            lines = ['G: workflow.run_get(runId=' + run_id + ")['run']['status'] == " + _json.dumps('completed'),
                     'run workflows.resume-run(runId=' + run_id + ')']
        elif short == 'save' and isinstance(args.get('workflow'), dict):
            # The id it is saved under: a routine without one gets it from its title.
            from .cl.workflow_effects import _service, saved_id
            saved = saved_id(args, _service(protocol) if protocol is not None else None)
            lines = ['G: workflow.get(id=' + _json.dumps(saved) + ")['workflow'] != None",
                     'run workflows.keep(workflow=' + _json.dumps(args['workflow'], ensure_ascii=False) + ')']
        elif short == 'schedule' and args.get('id') and args.get('requestId') and args.get('afterSeconds'):
            lines = ['G: schedule.list().schedules != None',
                     'run workflows.schedule-run(id=' + identity + ', requestId=' + _json.dumps(str(args['requestId']))
                     + ', afterSeconds=' + _json.dumps(args['afterSeconds']) + ', inputs=' + inputs + ')']
        elif short == 'nightshift' and args.get('id'):
            lines = ['G: nightshift.tasks().tasks != None', 'run workflows.hand-to-nightshift(id=' + identity + ', inputs=' + inputs + ')']
        elif short == 'evolve' and args.get('id'):
            lines = ['G: workflow.get(id=' + identity + ")['workflow'] != None", 'run workflows.improve(id=' + identity + ')']
        else:
            lines = ['G: workflow.list().workflows != None', 'do workflow.' + short + '(' + arguments + ')', 'done()']
        if lines[-1] != 'done()':
            lines.append('done()')  # the host settles the goal against the store, so the chat's CL task completes
        program = chr(10).join(lines)
        return {'ok': False, 'status': 'cl_goal_required',
                'error': 'Execute this observer-bound workflow action through neyvia.cl (the G line is the goal the host checks against the run store or the library; the procedure runs the action under its bound check): ' + program,
                'recovery': {'tool': 'neyvia.cl', 'arguments': {'lines': program}}}
    if name == 'neyvia.message':
        # A direct request has not sent anything. Return the existing checked
        # procedure, rather than asking every model to rediscover its alias.
        # This is a recipe only: the CL/manual/scope and fresh-effect checks
        # still execute on the caller's next call, with its existing authority.
        import json as _json
        from .cl.protocol import unwrap
        destination, text = args.get('to'), args.get('text')
        request_id = args.get('requestId')
        # The advertised schema includes requestId and waitSeconds, so a caller
        # sending them gets the recipe, not a dead end (7 Dec: a lead chat's
        # message with a requestId was refused with no recovery). The procedure
        # waits a fixed 60 s, so waitSeconds is accepted and not forwarded.
        problems = []
        if set(args) - {'to', 'text', 'from', 'requestId', 'waitSeconds'}:
            problems.append('unknown fields ' + ', '.join(sorted(set(args) - {'to', 'text', 'from', 'requestId', 'waitSeconds'})))
        if not isinstance(destination, str) or not destination.strip():
            problems.append('to must be the exact destination id')
        if not isinstance(text, str) or not text.strip() or len(text) > 100000:
            problems.append('text must be 1 to 100,000 characters')
        if 'from' in args and not isinstance(args['from'], str):
            problems.append('from must be text')
        if request_id is not None and (not isinstance(request_id, str) or not 1 <= len(request_id) <= 160):
            problems.append('requestId must be 1 to 160 characters')
        if problems:
            return {'ok': False, 'status': 'cl_goal_required',
                    'error': 'No message was sent: ' + '; '.join(problems) + '. Use agents.send-message with a nonempty exact destination and text (at most 100,000 characters); the host resolves the sender. Read help("agents.send-message").'}
        if request_id is None:
            import uuid as _uuid
            request_id = 'msg-' + _uuid.uuid4().hex[:16]  # the procedure binds its delivery check to a requestId
        observed = unwrap(protocol.gateway.call_native('neyvia.agents.deliveries', {'to': destination}))
        baseline = observed.get('lastId') if isinstance(observed, dict) else None
        if type(baseline) is not int or baseline < 0:
            return {'ok': False, 'status': 'cl_goal_required',
                    'error': 'Message delivery history is unavailable. Read help("agents.send-message") and reconcile the destination before sending; no message was sent.'}
        quote = lambda value: _json.dumps(value, ensure_ascii=False, allow_nan=False)
        inputs = {'to': destination, 'text': text, 'requestId': request_id}
        if 'from' in args:
            inputs['sender'] = args['from']  # legacy hint; never sender authority
        arguments = ', '.join(key + '=' + quote(value) for key, value in inputs.items())
        lines = ('G: agents.deliveries(to=' + quote(destination) + ').lastId > ' + str(baseline)
                 + '\nrun agents.send-message(' + arguments + ')\ndone()')
        return {'ok': False, 'status': 'cl_goal_required',
                'error': 'No message was sent. Call neyvia.cl once with the supplied observer-bound agents.send-message recipe. Its fresh event check proves admission, not a recipient reply. Reconcile an unknown outcome before retrying.',
                'recovery': {'tool': 'neyvia.cl', 'arguments': {'lines': lines}}}
    if name in RUN_RECIPE:
        return model3d_recipe(name, args, protocol.gateway.root)
    if name == 'neyvia.vfx.make':
        # The G line re-reads every module this call writes the way a game will (cl/vfx_effects.py observes the receipt).
        import json as _json
        from .caller_paths import results_folder
        from .cl.vfx_effects import modules
        args = dict(args)
        if not args.get('out'):
            args['out'] = str(results_folder(protocol.gateway.root, 'vfx'))
        quote = lambda value: _json.dumps(value, ensure_ascii=False, allow_nan=False)
        arguments = ', '.join(key + '=' + quote(value) for key, value in args.items())
        lines = 'G: vfx.check(paths=' + quote(modules(args)) + ').ok == True\ndo vfx.make(' + arguments + ')\ndone()'
        return {'ok': False, 'status': 'cl_goal_required',
                'error': 'Draw the flipbooks through neyvia.cl (G re-checks every module it writes): ' + lines.replace('\n', ' | '),
                'recovery': {'tool': 'neyvia.cl', 'arguments': {'lines': lines}},
                'next': 'Open <out>/sheets.png before using a sheet; receipt.json has the checks per sheet.'}
    if name == 'neyvia.texture.make':
        # The G line re-reads every material this call writes the way it will tile (cl/texture_effects.py observes
        # the receipt); a seam or a broken value fails the goal, not just the receipt.
        import json as _json
        from .caller_paths import results_folder
        from .neyvia_texture import names_for
        args = dict(args)
        if not args.get('out'):
            args['out'] = str(results_folder(protocol.gateway.root, 'textures'))
        quote = lambda value: _json.dumps(value, ensure_ascii=False, allow_nan=False)
        arguments = ', '.join(key + '=' + quote(value) for key, value in args.items())
        lines = ('G: texture.check(dir=' + quote(args['out']) + ', names=' + quote(names_for(args)) + ').ok == True\n'
                 'do texture.make(' + arguments + ')\ndone()')
        return {'ok': False, 'status': 'cl_goal_required',
                'error': 'Draw the materials through neyvia.cl (G re-checks every map it writes): ' + lines.replace('\n', ' | '),
                'recovery': {'tool': 'neyvia.cl', 'arguments': {'lines': lines}},
                'next': 'Open <out>/NAME-preview.png and a full-size albedo crop before using a material.'}
    if name == 'neyvia.art.judge':
        # Only an overlay makes art.judge a write; the G line measures the same frame again, read-only.
        import json as _json
        quote = lambda value: _json.dumps(value, ensure_ascii=False, allow_nan=False)
        arguments = ', '.join(key + '=' + quote(value) for key, value in args.items())
        lines = 'G: art.judge(image=' + quote(args.get('image')) + ').ok == True\ndo art.judge(' + arguments + ')\ndone()'
        return {'ok': False, 'status': 'cl_goal_required',
                'error': 'Draw the overlay through neyvia.cl: ' + lines.replace('\n', ' | '),
                'recovery': {'tool': 'neyvia.cl', 'arguments': {'lines': lines}},
                'next': 'Open the overlay: eye rings, thirds, the two-value read and the heat map.'}
    if name in ('neyvia.art.cut', 'neyvia.art.shelf'):
        # The G line measures the input frame (read-only); the effect check reads back what the call writes.
        import json as _json
        quote = lambda value: _json.dumps(value, ensure_ascii=False, allow_nan=False)
        tool = name.split('.')[-1]
        frame = args.get('image') if tool == 'cut' else (args.get('images') or [None])[0]
        arguments = ', '.join(key + '=' + quote(value) for key, value in args.items())
        lines = 'G: art.judge(image=' + quote(frame) + ').ok == True\ndo art.' + tool + '(' + arguments + ')\ndone()'
        return {'ok': False, 'status': 'cl_goal_required',
                'error': 'Run art.' + tool + ' through neyvia.cl: ' + lines.replace('\n', ' | '),
                'recovery': {'tool': 'neyvia.cl', 'arguments': {'lines': lines}},
                'next': 'Then art.shelf the candidates with neighbours and a sheet, and look at the sheet at 100%.' if tool == 'cut' else 'Open the sheet at 100%: the green bar marks each candidate on its shelf.'}
    from .cl.gameart_effects import KINDS as GAMEART, CHECK_KIND, main_file
    if name in GAMEART:
        # LAYA 2D makers (cl/gameart_effects.py observe the receipt.json the call writes): a fixed out folder lets
        # the G line re-measure the very file this call makes with the read-only gameart.check.
        from .caller_paths import results_folder
        kind = GAMEART[name]
        args = {**args, 'name': args.get('name') or kind}
        if not args.get('out'):
            args['out'] = str(results_folder(protocol.gateway.root, 'gameart', str(args['name'])))
        from .neyvia_game_art import place
        args['out'] = str(place(args['out'], protocol.gateway.root))
        arguments = ', '.join(key + '=' + repr(value) for key, value in args.items())
        lines = ('G: gameart.check(kind=' + repr(CHECK_KIND[kind]) + ', image=' + repr(main_file(name, args)) + ').ok == True\n'
                 'do ' + name.removeprefix('neyvia.') + '(' + arguments + ')\ndone()')
        return {'ok': False, 'status': 'cl_goal_required',
                'error': 'Run the LAYA 2D maker through neyvia.cl (G re-measures the file it writes): ' + lines,
                'recovery': {'tool': 'neyvia.cl', 'arguments': {'lines': lines}}}
    if name in {'neyvia.redteam.variants', 'neyvia.redteam.start',
                'neyvia.redteam.stop', 'neyvia.redteam.resume'}:
        import hashlib as _hashlib
        if name == 'neyvia.redteam.variants':
            identity = 'redteam-variant-' + _hashlib.sha256(args['requestId'].encode()).hexdigest()[:24]
            goal = 'redteam.variant(id=' + repr(identity) + ').exists == True'
        elif name == 'neyvia.redteam.start':
            identity = 'redteam-' + _hashlib.sha256(args['requestId'].encode()).hexdigest()[:24]
            goal = 'redteam.status(id=' + repr(identity) + ').exists == True'
        elif name == 'neyvia.redteam.stop':
            goal = 'redteam.status(id=' + repr(args['id']) + ').stopRequested == True'
        else:
            goal = 'redteam.status(id=' + repr(args['id']) + ').exists == True'
        arguments = ', '.join(key + '=' + repr(value) for key, value in args.items())
        lines = 'G: ' + goal + '\ndo ' + name.removeprefix('neyvia.') + '(' + arguments + ')\ndone()'
        return {'ok': False, 'status': 'cl_goal_required',
                'error': 'Run the red-team action through neyvia.cl with the saved receipt observer. Dispatch is not target success: ' + lines,
                'recovery': {'tool': 'neyvia.cl', 'arguments': {'lines': lines}}}
    if name in {'neyvia.jbheaven.graph.save', 'neyvia.jbheaven.alphabet.save', 'neyvia.jbheaven.graph.run'}:
        from .neyvia_jbheaven import _identity
        kind = ('graph' if name.endswith('graph.save') else
                'alpha' if name.endswith('alphabet.save') else 'run')
        identity = _identity(kind, args['requestId'])
        observer = {'graph': 'jbheaven.graph', 'alpha': 'jbheaven.alphabet', 'run': 'jbheaven.run'}[kind]
        goal = observer + '(id=' + repr(identity) + ').exists == True'
        arguments = ', '.join(key + '=' + repr(value) for key, value in args.items())
        lines = 'G: ' + goal + '\ndo ' + name.removeprefix('neyvia.') + '(' + arguments + ')\ndone()'
        return {'ok': False, 'status': 'cl_goal_required',
                'error': 'Use neyvia.cl with this saved JBHEAVEN receipt observer: ' + lines,
                'recovery': {'tool': 'neyvia.cl', 'arguments': {'lines': lines}}}
    from .neyvia_settings import THEMES
    from .cl.protocol import unwrap
    quote = repr
    identity = quote(args.get('id', ''))
    recipes = {
        'neyvia.timer.start': ('neyvia.start-named-timer',
            {'id': args.get('id'), 'name': args.get('label'), 'seconds': args.get('targetSeconds', 600)},
            f'timer.read(id={identity}).timer.status == "running"'),
        'neyvia.timer.lap': ('neyvia.lap-timer',
            {key: args.get(key) for key in ('id', 'lapId', 'label')},
            f'timer.read(id={identity}).timer.lapCount > 0'),
        'neyvia.timer.stop': ('neyvia.stop-timer', {'id': args.get('id')},
            f'timer.read(id={identity}).timer.status == "stopped"'),
        'neyvia.view.theme': ('neyvia.set-theme', {'theme': args.get('theme')},
            'settings.get().settings.theme == ' + quote(next((key for key, value in THEMES.items() if value == args.get('theme')), args.get('theme')))),
        'neyvia.pane.show': ('neyvia.show-pane', {'kind': args.get('kind'), 'target': args.get('target', '')},
            'pane.observe().mounted == True and pane.observe().visible == True and pane.observe().kind == ' + quote(args.get('kind'))),
        'neyvia.app.open': ('neyvia.open-app', {'app': args.get('app'), 'target': args.get('target', '')},
            'view.state().state.dom.mounted == True'),
        # The files manual's create-and-verify procedure; G re-reads the folder (Haiku's direct mkdir: 46 of 46 refused).
        'neyvia.files.mkdir': ('files.verify-effect-files-mkdir', {'path': args.get('path')},
            'files.stat(path=' + quote(args.get('path')) + ').kind == "folder"'),
    }
    if name == 'neyvia.timer.start' and 'targetSeconds' not in args:
        recipes[name] = ('neyvia.start-timer',
            {'id': args.get('id'), 'label': args.get('label')},
            f'timer.read(id={identity}).timer.status == "running"')
    if name == 'neyvia.timer.start' and args.get('chatId'):
        recipes[name] = ('neyvia.estimate-chat-task',
            {'id': args.get('id'), 'name': args.get('label'), 'seconds': args.get('targetSeconds'), 'chatId': args['chatId']},
            f'timer.read(id={identity}).timer.sessionId == ' + quote(args['chatId']))
    if name == 'neyvia.timer.revise':
        recipes[name] = ('neyvia.revise-estimate',
            {key: args.get(key) for key in ('id', 'remainingSeconds', 'reason', 'revisionId')},
            f'timer.read(id={identity}).timer.revisions != []')
    if name == 'neyvia.view.arrange':
        layout = unwrap(protocol.gateway.call_native('neyvia.view.state', {})).get('state', {}).get('layout', {})
        recipes[name] = ('neyvia.arrange-view',
            {key: args.get(key, layout.get(key)) for key in ('order', 'dock', 'canopy', 'sidebarHidden', 'widgets')},
            'view.state().state.dom.mounted == True')
    recipe = recipes.get(name)
    if recipe is None:
        from .cl.effects import supported
        return (None if supported(name, args) else procedure_recipe(name, args)) or single_change(name, args)
    procedure, inputs, goal = recipe
    arguments = ', '.join(key + '=' + quote(value) for key, value in inputs.items())
    lines = f'G: {goal}\nrun {procedure}({arguments})\ndone()'
    return {'ok': False, 'status': 'cl_goal_required',
            'error': f'Use neyvia.cl with an observer G and the current manual procedure: run {procedure}({arguments}). Call neyvia.cl once with lines:\n{lines}',
            'recovery': {'tool': 'neyvia.cl', 'arguments': {'lines': lines}}}


def single_change(name, args):
    """The neyvia.cl call for one change on its own. It needs no G line: the host derives the check (the tool's own effect
    module, or cl/host_effects.py), says what it looked at and what it found."""
    import json as _json
    short = name.removeprefix('neyvia.')
    lines = 'do ' + short + '(' + ', '.join(key + '=' + _json.dumps(value, ensure_ascii=False, default=str) for key, value in args.items()) + ')'
    return {'ok': False, 'status': 'cl_goal_required', 'error': 'Run it through neyvia.cl; the host checks the result itself: ' + lines,
            'recovery': {'tool': 'neyvia.cl', 'arguments': {'lines': lines}}}


def bind_task(protocol, args):
    """HTTP/MCP callers may bind the same intent native chat already supplies."""
    if 'task' not in args:
        return args
    task = args['task']
    if not isinstance(task, str) or not task.strip() or len(task) > 2000:
        raise ValueError('CL task must be nonempty user intent of at most 2000 characters')
    protocol.gateway.cl_task_text = task
    host = protocol.host
    if host is not None and host.task_text != task:
        host.learn_route()  # the earlier request is over: its tools belong to it, not to this one
        host.task_text = task
        host.laya_route_verdict = None
        host.laya_route_learned = False
        host.routed_by_laya = None
    return {key: value for key, value in args.items() if key != 'task'}
