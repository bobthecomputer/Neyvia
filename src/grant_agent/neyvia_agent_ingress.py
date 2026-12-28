"""Authenticated connected-agent tool ingress over the existing host gateway."""
from __future__ import annotations

from concurrent.futures import Future
import logging
from pathlib import Path

from .agent_call_binding import validate

log = logging.getLogger("neyvia.agent_ingress")

INTERPRETERS = frozenset({"neyvia.cl", "neyvia.cl.describe", "neyvia.cl.completion", "neyvia.program.run", "neyvia.native.call"})


class _ReadOnlyWorkspace(PermissionError):
    """The host refused this exact file action before dispatch."""

    def __init__(self, tool):
        super().__init__("Mutation is outside this run's saved launch ceiling: " + tool)
        self.tool = tool


class _ReadOnlyCommand(PermissionError):
    """The host refused this exact command before dispatch."""

    def __init__(self, tool):
        super().__init__("Tool requires the run's Full access grant: " + tool)
        self.tool = tool


class _FullAccessNeeded(PermissionError):
    """The host refused this exact action before dispatch: this chat's access does not cover it."""

    def __init__(self, tool, message):
        super().__init__(message + tool)
        self.tool = tool


class _NoSuchTool(PermissionError):
    """The host knows no tool by this name, so nothing was dispatched."""

    def __init__(self, tool, message):
        super().__init__(message)
        self.tool = tool


class _NeverForAgents(PermissionError):
    """The host refused this exact action before dispatch: no access level gives it to an agent."""

    def __init__(self, tool):
        super().__init__("Agents cannot run this at any access level: " + tool)
        self.tool = tool


def _unexpected(protocol, body, exc):
    """What a tool's own unexpected error tells the agent: which input was missing when it was one, else what it was."""
    args = body.get("arguments") if isinstance(body.get("arguments"), dict) else {}
    tool = str(args.get("toolId") if body.get("tool") == "neyvia.native.call" else body.get("tool") or "")
    spec = protocol.gateway.native._specs.get(tool)
    missing = exc.args[0] if isinstance(exc, KeyError) and exc.args else None
    if spec is not None and isinstance(missing, str) and missing in (spec.input_schema.get("properties") or {}):
        return f"{tool} needs {missing}, which this call left out."
    return f"{tool or 'The tool'} stopped on an error it did not expect: {type(exc).__name__}: {str(exc)[:300]}"


def _failed(handler, protocol, body, exc):
    from .web_backend import _json_response
    log.error("an agent's call of %s failed", body.get("tool") if isinstance(body, dict) else None, exc_info=exc)
    _json_response(handler, 500, {"ok": False, "code": "tool_failed",
                                  "error": _unexpected(protocol, body, exc) if protocol is not None and isinstance(body, dict)
                                  else "Neyvia could not take this call: " + type(exc).__name__})


def _read_only_project(native, project, copy):
    """In a read-only chat the project's own full paths mean the same files in its copy, and git is asked about the project:
    the copy has no .git. What the copy leaves out (keys, sign-ins) and everything outside the project stay closed."""
    from .read_only_workspace import same_file_in
    from .workspace_git import status_of_project

    def in_copy(handler):
        def call(args):
            try:
                return handler({**args, "path": same_file_in(copy, args.get("path"), copy, project)})
            except ValueError as exc:
                if str(copy) not in str(exc):
                    raise
                raise ValueError(str(exc).replace(str(copy), str(project))) from exc  # the folder the person knows
        return call

    for name in ("workspace.read", "image.inspect_asset", "video.inspect", "video.digest", "host.prepare_file"):
        if name in native._handlers:
            native._handlers[name] = in_copy(native._handlers[name])
    if "workspace.git.status" in native._handlers:
        native._handlers["workspace.git.status"] = lambda args: status_of_project(project, copy, args)


def _bound_native_call(gateway, args):
    """Dispatch an exact private envelope; authority belongs to the inner call."""
    if (not isinstance(args, dict) or set(args) != {"toolId", "arguments", "actionId"}
            or not isinstance(args["toolId"], str) or not args["toolId"].strip()
            or args["toolId"] == "neyvia.native.call"
            or not isinstance(args["arguments"], dict)
            or not isinstance(args["actionId"], str)):
        raise ValueError("Invalid bound native call envelope")
    return gateway.call_native(args["toolId"], args["arguments"], action_id=args["actionId"])


def protocol_for(backend, secret, *, project=None):
    """Resolve a host-issued binding without borrowing an owner's interpreter."""
    from .connected_sessions.broker import broker_for
    from .neyvia_workspace_tools import workspace_for

    broker = broker_for(backend.root, backend)

    def is_live(run_id, session_id):
        from .chat_work_recovery import owner_pause_blocks_run
        with broker._lock:
            run = broker._live.get(run_id)
        if run is None:
            # Not one of this service's own turns: a shared goal works in a program of its own, whose agents use the same
            # tools here. ``validate`` compares the grants of the saved run with those of the credential next, as for any.
            from .neyvia_conductor import helper_stopped
            saved = broker.store.carried_elsewhere(run_id)
            return bool(saved is not None and saved.get("sessionId") == session_id
                        and not owner_pause_blocks_run(backend.root, saved.get("planRecoveryScope"))
                        and not helper_stopped(backend.root, run_id))
        with broker._lock:
            from .warm_sessions import context_adapter_matches
            from .connected_binding import adapter_matches as connected_adapter_matches
            return bool(not run.terminal and not run.stop_requested
                        and not owner_pause_blocks_run(backend.root, run.data.get('planRecoveryScope'))
                        and not getattr(run, "memory_revoked", False)
                        and not run.data.get("stopSource")
                        and run.data.get("state") == "running" and not run.data.get("pendingRequest")
                        and (context_adapter_matches(run) or connected_adapter_matches(run))
                        and run.data.get("sessionId") == session_id)

    def binding():
        return validate(backend.root, secret, project=project, is_live=is_live)

    principal, grants = binding()
    key = grants["runId"], grants["grantDigest"]
    workspace = workspace_for(backend.root, backend)
    with workspace.lock:
        if not hasattr(workspace, "agent_cl_protocols"):
            workspace.agent_cl_protocols, workspace.agent_cl_initializers = {}, {}
        if key in workspace.agent_cl_protocols:
            return principal, workspace.agent_cl_protocols[key]
        future = workspace.agent_cl_initializers.get(key)
        creator = future is None
        if creator:
            future = workspace.agent_cl_initializers[key] = Future()
    if not creator:
        return principal, future.result()  # Never wait under the shared UI lock.
    try:
        from .cl.protocol import Protocol
        from .native_tools import NativeToolRegistry
        from .neyvia_gateway import NeyviaToolGateway
        from .connected_sessions.registry import parse_session_id
        authority = grants["nativeAuthority"]
        conversation = parse_session_id(principal.identity)[2]
        gateway = NeyviaToolGateway(Path(authority["executionRoot"]),
            allow_mutations=authority["allowMutations"],
            permission_mode=authority["permissionMode"],
            allowed_mutation_tools=set(authority["mutationTools"]),
            action_root=backend.root, action_scope=conversation,
            managed_capabilities=False)
        # The app's own services (the shared browser and its engine) live under the state root, like the neyvia.*
        # handlers below; CL effect snapshots read them there, not in the chat's folder.
        gateway.service_root = backend.root
        gateway.calling_chat = principal.identity
        gateway.project_folder = Path(grants["project"])  # the chat's project, when its tools work in a copy of it
        # workspace.* stays rooted in the admitted execution directory. The
        # app-owned neyvia.* handlers use the real host broker, as the existing
        # worker loopback bridge does; no second broker is created in a project.
        service_native = NativeToolRegistry(backend.root)
        for name, spec in service_native._specs.items():
            if name.startswith("neyvia."):
                gateway.native._specs[name] = spec
                if name in service_native._handlers:
                    gateway.native._handlers[name] = service_native._handlers[name]
                else:
                    gateway.native._handlers.pop(name, None)
        # Files retains the host handler and host-owned places/undo state, but
        # relative arguments in this bound gateway mean the admitted project.
        # Do not resolve here: the existing Files guard must resolve symlinks,
        # enforce protected paths and check the host's allowed places.
        file_fields = {
            "neyvia.files.list": ("path",), "neyvia.files.stat": ("path",),
            "neyvia.files.mkdir": ("path",), "neyvia.files.trash": ("path",),
            "neyvia.files.move": ("from", "to"),
        }
        def bound_files(handler, fields):
            def call(args):
                args = dict(args)
                for field in fields:
                    value = args.get(field)
                    if not isinstance(value, str) or not value.strip():
                        continue  # Preserve list's places and existing empty-path errors.
                    given = Path(value.strip()).expanduser()
                    if not given.is_absolute():
                        if given.drive or given.root:
                            raise ValueError("Use a full path or a project-relative path")
                        args[field] = str(gateway.root / given)
                return handler(args)
            return call
        for name, fields in file_fields.items():
            if name in gateway.native._handlers:
                gateway.native._handlers[name] = bound_files(gateway.native._handlers[name], fields)
        if authority["permissionMode"] == "full-access":
            from .native_access import FULL_ACCESS_DENIED
            # The trusted launch snapshot includes host-provided tools which
            # were absent from the execution-directory registry at construction.
            # Overlay their handlers first, then retain only saved registered
            # names. Neither later registrations nor default Full may widen it.
            gateway.allowed_mutation_tools = (
                set(authority["mutationTools"]) & set(gateway.native._specs)
            ) - FULL_ACCESS_DENIED
        # The authenticated broker may run workspace tools in a disposable
        # mirror. Native chat history belongs to the stored launch project.
        if (parse_session_id(principal.identity)[0] == "neyvia"
                and authority.get("source") == "native-launch-v1"
                and authority["permissionMode"] == "read-only" and not authority["allowMutations"]):
            from .fading_tools import ProjectHistory
            gateway.chat_history = ProjectHistory(Path(grants["project"]), conversation)
            from .read_only_workspace import is_read_only_copy
            if is_read_only_copy(gateway.root):
                _read_only_project(gateway.native, Path(grants["project"]), gateway.root)
        gateway.agent_binding_key = key
        gateway.cl_task_id = grants["runId"]
        gateway.cl_task_text = grants["taskText"]
        gateway.task_goal_root = backend.root
        with broker._lock:
            live = broker._live.get(grants["runId"])
            gateway.memory_context = getattr(live, "memory_context", None)

        def authorize(name, arguments):
            sender, current = binding()  # Stop, revocation and changed grants fail on every action.
            if sender != principal or (current["runId"], current["grantDigest"]) != key:
                raise PermissionError("Agent binding changed")
            if current.get("narrowedTo"):
                from .connected_binding import normalize_mode
                from .native_access import mutation_tools_for_mode
                now = normalize_mode(current["narrowedTo"]) or "read-only"
                if gateway.permission_mode != now:
                    gateway.permission_mode, gateway.allow_mutations = now, now != "read-only"
                    gateway.allowed_mutation_tools = set(gateway.allowed_mutation_tools or ()) & set(mutation_tools_for_mode(now))
            from .tool_doors import door_of
            if name in INTERPRETERS or door_of(name):
                return  # The same guard applies to every nested native call.
            exact = name if name in gateway.native._specs else "neyvia." + name
            scope = (current.get("toolScope") or {}).get("tools") or []
            if scope and exact not in scope:
                raise PermissionError("Tool is outside this run's exact scope: " + exact)
            spec = gateway.native._specs.get(exact)
            if spec is None:
                from .tool_doors import unknown
                raise _NoSuchTool(name, unknown(name, gateway.native._specs))
            if exact.startswith("neyvia.memory.") and gateway.memory_context is None:
                raise PermissionError("Neyvia's memory is not open to this run, so nothing was looked up or saved. Go on without it.")
            if exact in {"neyvia.message", "neyvia.agents.message"}:
                # Recheck before journal lookup as well as actual dispatch: a
                # prior saved success never overrides a later Stop/decision.
                target = arguments.get("to") or arguments.get("childId") or arguments.get("id")
                if target:
                    from .claude_code_activity import _resolve
                    from .agent_message_authority import admit, resolve_destination
                    canonical, _, _ = _resolve(workspace, str(target))
                    resolved = resolve_destination(broker, canonical)
                    requested = resolved if resolved != canonical else str(target)
                    canonical = resolved
                    admit(broker, canonical, sender=principal, requested=requested,
                          control=arguments.get('action') == 'stop', observe=arguments.get('action') == 'stop')
            from .native_access import FULL_ACCESS_DENIED
            from .neyvia_gateway import FULL_ACCESS_ONLY
            from .workspace_intelligence import COLLABORATION_NOTE_TOOLS
            if exact in FULL_ACCESS_ONLY and gateway.permission_mode != "full-access":
                if (exact in {"terminal.exec", "python.kernel"} and gateway.permission_mode == "read-only"
                        and current["nativeAuthority"]["permissionMode"] == "read-only"
                        and not current["nativeAuthority"]["allowMutations"]):
                    raise _ReadOnlyCommand(exact)
                raise _FullAccessNeeded(exact, "Tool requires the run's Full access grant: ")
            # The gateway clamps observational preview output to its managed
            # artifact. A journey still needs a mutation grant.
            observation = (exact == "preview.screenshot" or
                           exact == "preview.taste" and not arguments.get("journey"))
            # Legacy app tools use `none` even for changes. Reuse CL's exact,
            # argument-aware classification instead of treating that as a grant.
            with protocol.lock:
                protocol._ensure_manuals(exact + "()")
                mutating = protocol._mutating(exact, arguments)
            from .native_access import allowed_without_grant
            review = allowed_without_grant(gateway, exact, arguments)
            if mutating and (not current["nativeAuthority"]["allowMutations"]
                             or exact not in current["nativeAuthority"]["mutationTools"] and not review):
                if (exact in {"workspace.write", "workspace.patch", "workspace.edit"}
                        and current["nativeAuthority"]["permissionMode"] == "read-only"
                        and not current["nativeAuthority"]["allowMutations"]):
                    raise _ReadOnlyWorkspace(exact)
                if exact in FULL_ACCESS_DENIED:
                    raise _NeverForAgents(exact)
                raise _FullAccessNeeded(exact, "Mutation is outside this run's saved launch ceiling: ")
            if (mutating
                    and exact not in COLLABORATION_NOTE_TOOLS and not observation):
                if (not gateway.allow_mutations or gateway.allowed_mutation_tools is not None
                        and exact not in gateway.allowed_mutation_tools and not review):
                    if exact in FULL_ACCESS_DENIED:
                        raise _NeverForAgents(exact)
                    raise _FullAccessNeeded(exact, "Mutation is outside this run's grants: ")

        # The fence spans the canonical checks and the actual board handler.
        # This hook is installed only on the host-authenticated gateway.
        from contextlib import contextmanager
        @contextmanager
        def board_context(work_id):
            from .chat_work_recovery import plan_control_fence, validate_scope_locked
            from .chat_work_team import BOARD_CALLER
            with plan_control_fence(backend.root, work_id):
                sender, current = binding()
                if sender != principal or (current["runId"], current["grantDigest"]) != key:
                    raise PermissionError("Agent binding changed")
                record = broker.store.run_binding(current["runId"])
                if not isinstance(record, dict):
                    raise PermissionError("Bound board run is missing")
                scope = record.get("planRecoveryScope")
                if scope is None:
                    from .chat_work_team import legacy_board_context
                    # Legacy saves and board effects share the transition lock;
                    # no provider operation runs while it is held.
                    with legacy_board_context(workspace, broker, work_id, current, binding):
                        yield
                    return
                if not isinstance(scope, dict) or scope.get("workId") != work_id:
                    raise PermissionError("Native board access requires an approved recovery dispatch")
                row, worker, dispatch = validate_scope_locked(backend.root, scope)
                # _plan_runs_locked verifies the immutable original and its exact
                # broker link, without get_run's recovery/provider path.
                _, records = broker._plan_runs_locked(dispatch["requestId"], scope)
                if (not records or records[-1].get("runId") != current["runId"]
                        or records[-1].get("sessionId") != current["sessionId"]
                        or records[-1].get("nativeAuthority") != current["nativeAuthority"]
                        or worker.get("runId") != dispatch["requestId"]
                        or worker.get("sessionId") not in (None, current["sessionId"])
                        or worker.get("stopRequested")
                        or worker.get("status") not in {"dispatch_pending", "dispatched", "queued", "running", "recovery_pending"}
                        or current["sessionId"] == row.get("mainChatId")):
                    raise PermissionError("Native run is not the active plan worker")
                marker = BOARD_CALLER.set((str(backend.root.resolve()), current["project"],
                                           "codex-run:" + current["runId"], "native-worker", worker["id"]))
                try:
                    yield
                finally:
                    BOARD_CALLER.reset(marker)

        @contextmanager
        def host_request_scope(tool, arguments, *, preflight=False):
            from .agent_host_requests import begin, finish
            from . import agent_host_history as history
            # Order is broker lock -> ledger lock. Neither is held through a
            # handler, provider interrupt, plan fence or completion observer.
            with broker._lock:
                sender, current = binding()
                if sender != principal or (current['runId'], current['grantDigest']) != key:
                    raise PermissionError('Agent binding changed')
                request = begin(backend.root, current['runId'], current['grantDigest'], tool)
                ticket = history.begin(backend.root, run_id=current['runId'], grant_digest=current['grantDigest'],
                    request_id=request, tool=tool, arguments=arguments, preflight=preflight)
            returned_receipt = {'schema': history.RECEIPT_SCHEMA, 'available': False, 'reason': 'host_history_unavailable'}
            try:
                yield returned_receipt
            except BaseException:
                finish(backend.root, current['runId'], request, uncertain=True)
                history.finish(backend.root, ticket, uncertain=True)
                raise
            else:
                finish(backend.root, current['runId'], request)
                traced = history.finish(backend.root, ticket)
                if traced is not None:
                    returned_receipt.clear()
                    returned_receipt.update(traced)

        gateway.host_request_scope = host_request_scope
        gateway.board_context = board_context
        gateway.call_authorizer = authorize
        from .neyvia_missions import bind_worker_gateway, running_task
        if task := running_task(backend.root, grants["runId"]):  # a night task's pictures: what was approved at its start
            bind_worker_gateway(gateway, backend.root, task)
        protocol = Protocol(gateway, lazy_manuals=True)
        binding()  # Construction must not publish a protocol for a run that stopped meanwhile.
        with workspace.lock:
            workspace.agent_cl_protocols[key] = protocol
            workspace.agent_cl_initializers.pop(key, None)
            while len(workspace.agent_cl_protocols) > 64:
                workspace.agent_cl_protocols.pop(next(iter(workspace.agent_cl_protocols)))
        future.set_result(protocol)
        return principal, protocol
    except BaseException as exc:
        with workspace.lock:
            workspace.agent_cl_initializers.pop(key, None)
        future.set_exception(exc)
        raise


def serve_bound(backend, handler, *, preflight=False):
    """Only this branch handles a present binding; invalid never means owner."""
    from .web_backend import _json_response, _read_json_body
    from .neyvia_workspace_tools import workspace_for
    protocol, body = None, {}
    try:
        # Authenticate before constructing gateways or reading tool arguments.
        principal, protocol = protocol_for(backend, handler.headers.get("X-Neyvia-Agent-Binding"))
        body = _read_json_body(handler)
        if not isinstance(body, dict):
            raise ValueError("Tool request must be an object")
        if body.get("_expectedStateRoot") and Path(body["_expectedStateRoot"]).resolve() != backend.root.resolve():
            raise PermissionError("Tool service belongs to another workspace")
        claimed_project = body.get("project")
        if claimed_project is not None:
            protocol_for(backend, handler.headers.get("X-Neyvia-Agent-Binding"), project=claimed_project)
        name, args = str(body.get("tool") or ""), body.get("arguments") or {}
        if not name.startswith("neyvia.") or not isinstance(args, dict):
            raise ValueError("Choose a neyvia.* tool and an argument object")
        protocol.gateway.authorize_call(name, args)
        workspace = workspace_for(backend.root, backend)
        from .connected_sessions.authors import sender_scope
        from .mod_call_lanes import within
        from .resource_admission import CALLER_RUN

        def answered():
            CALLER_RUN.set(protocol.gateway.agent_binding_key[0])  # this thread serves one call of this run
            with sender_scope(principal), protocol.gateway.host_request_scope(name, args, preflight=preflight) as host_receipt:
                if name == "neyvia.native.call":
                    if preflight:
                        raise ValueError("Bound native calls do not support wrapper preflight")
                    # The outer transport envelope is always successful; the inner
                    # receipt (including a refusal) is returned without reshaping.
                    result = {"ok": True, "result": _bound_native_call(protocol.gateway, args)}
                elif preflight:
                    from .neyvia_image_approval import preflight as check_preflight
                    result = check_preflight(workspace, name.removeprefix("neyvia."), args) or {"ok": True, "ready": True}
                elif name == "neyvia.cl.completion":
                    # Internal product finalization reads the SAME host's current
                    # observers. It never calls done() or fabricates completion.
                    if args.get("progressAttempt") is True:
                        from .neyvia_agent import _guard_cl_progress
                        _guard_cl_progress(protocol.gateway, protocol, '', '', finalizing=True)
                    blocker = getattr(protocol.gateway, "native_blocker", None)
                    result = ({"active": True, "status": "blocked", "reason": blocker}
                              if blocker else protocol.completion())
                    settled = getattr(protocol.gateway, "cl_settled", None)
                    if settled and not blocker:
                        # An unchanged done() refusal stops the "unfinished" nudges; it never blocks the turn.
                        protocol.gateway.cl_settled = None
                        result = {**result, "settled": True, "reason": settled}
                else:
                    from .neyvia_cl import call_owner
                    # Neither spoofed click metadata nor _dispatch grants authority.
                    result = call_owner(workspace, name, args, session=backend.authenticated_session(handler),
                        owner=backend.username, person=False, protocol=protocol, principal=principal)
            # Reserved metadata is minted by this authenticated host after durable
            # return, never copied from a caller or a nested tool's claimed receipt.
            return {**result, '_neyviaHostRequest': host_receipt}

        # Whose question this is, for where the chat may be sent: its id alone reads as a chat with Neyvia's own agent.
        from .chat_sharing import for_this_chat
        asked = for_this_chat(backend.root, answered, {"session_id": principal.identity})
        # The whole request scope moves with a call that outlives this answer, so it is never recorded as finished early.
        result = within(body, asked, who=principal.identity, shape=lambda value: value)
    except (PermissionError, ValueError) as exc:
        refusal = {"ok": False, "code": "agent_binding_refused", "error": str(exc)[:400]}
        if isinstance(exc, _ReadOnlyWorkspace):
            refusal.update(reason="read_only_workspace", toolId=exc.tool)
        elif isinstance(exc, _ReadOnlyCommand):
            refusal.update(reason="read_only_command", toolId=exc.tool)
        elif isinstance(exc, _FullAccessNeeded):
            refusal.update(reason="access_not_granted", toolId=exc.tool)
        elif isinstance(exc, _NeverForAgents):
            refusal.update(reason="never_for_agents", toolId=exc.tool)
        elif isinstance(exc, _NoSuchTool):
            refusal.update(reason="no_such_tool", toolId=exc.tool)
        _json_response(handler, 403, refusal)
    except Exception as exc:  # noqa: BLE001 - without an answer the connection just closed, and the agent learned nothing
        _failed(handler, protocol, body, exc)
    else:
        try:
            _json_response(handler, 200, {"ok": result.get("ok", True), "data": result})
        except (TypeError, ValueError) as exc:  # the result cannot be written as JSON; nothing was sent yet
            _failed(handler, protocol, body, exc)
    return True
