"""HTTP boundary for the UI bus, workspace tools, app registry and Night Shift."""
from __future__ import annotations

import json
import os
import time
from pathlib import Path
from urllib.parse import parse_qs, urlparse

from .ui_command_bus import bus_for
from .neyvia_workspace_tools import workspace_for


# The app's own controls for the owner's chats and runs. A click in the Neyvia window is the person's decision, so it
# runs directly; agents (no browser fetch headers, or an _agent label) keep CL's goal-bound path for every mutation.
PERSON_ACTIONS = frozenset({
    "neyvia.session.archive", "neyvia.session.pin", "neyvia.session.rename", "neyvia.session.move",
    "neyvia.view.transparency", "neyvia.mission.control", "neyvia.parallel.stop", "neyvia.autopilot.stop",
    "neyvia.agents.work_start",  # inline plan approval and controls; agent callers still need CL
    "neyvia.agents.work_state",  # the plan card reads the plan it shows; another chat's or a script's read stays refused
    # What's running (plan 37): Stop on a timer or a routine row, and Switched on / Remove / Put back.
    "neyvia.timer.stop", "neyvia.workflow.stop", "neyvia.agents.switch", "neyvia.agents.dismiss", "neyvia.agents.restore",
    # Settings > Clean-up: only the person may choose what Neyvia did not make (agent_cleanup.tool_result, items).
    "neyvia.files.cleanup",
    # Settings > Sidebar tidying and the sidebar's Clean: save the rule, archive the old chats it names, put them back.
    "neyvia.sidebar.policy", "neyvia.sidebar.tidy",
    # The Prompt picker under a Neyvia chat's box: star, use, rename or delete a favourite system prompt.
    "neyvia.system_prompts.save", "neyvia.system_prompts.use", "neyvia.system_prompts.remove",
    # The owner's red-team controls start/stop the named local campaign. Agents
    # continue through CL and their existing run grants.
    "neyvia.redteam.start", "neyvia.redteam.stop", "neyvia.redteam.resume",
    # The owner's workshop buttons save exact graph/alphabet versions and run
    # selected chains. Agent calls still use their normal CL admission path.
    "neyvia.jbheaven.graph.save", "neyvia.jbheaven.alphabet.save", "neyvia.jbheaven.graph.run",
    # Mobile Studio's buttons: Make the app, Preview, Build, Check, Stop, Put it on a phone, Get the compiler. The tools
    # stay kept out of agents' chats (native_access.HARNESS_KEEP_OUT_PREFIXES), and create and setup still ask first.
    "neyvia.mobile.create", "neyvia.mobile.preview", "neyvia.mobile.simulate", "neyvia.mobile.build",
    "neyvia.mobile.verify", "neyvia.mobile.stop", "neyvia.mobile.install", "neyvia.mobile.setup",
    # What the agent reads of a page, shown beside it: the pane opens that page in the private reader and closes it again.
    "neyvia.perception.browser.open", "neyvia.perception.browser.close",
    # The model picker's switch "Neyvia tools in Claude Code".
    "neyvia.claude.mods",
})


def from_window(handler, body):
    """A fetch from the Neyvia window itself: browsers add Sec-Fetch-Site, the agent clients send none."""
    from .neyvia_browser import trusted_origin
    return not body.get("_agent") and bool(handler.headers.get("Sec-Fetch-Site")) and trusted_origin(handler)


def from_person(handler):
    from .neyvia_browser import from_person
    return from_person(handler)


def person_request(handler, body):
    return str(body.get("tool") or "") in PERSON_ACTIONS and from_window(handler, body)


PERSON_REQUIRED = {"ok": False, "code": "person_required", "error": "Only the person does this. Do it in Neyvia's own window or on your phone."}


def bind_backend(backend):
    # Every request binds its backend here, so this never writes NEYVIA_UI_STATE_ROOT into os.environ: a test that
    # served one request left the whole process (and every later test) on its bus. The service process names its
    # state root once at start-up (web_backend.main), which agent workers inherit.
    service = workspace_for(backend.root, backend)
    service.bus.receivers_enabled = True
    from .connected_sessions import codex_host
    if codex_host.IN_SERVICE:
        service.bus.keep_open()
        from .kept_databases import keep
        keep(backend.root)
    if service._usage_broker is None:
        service.broker()
    from .neyvia_notify import notifier
    notifier(backend.root).kick()
    service.start_timers()
    try:
        from .claude_code_host import warm
        warm(backend.root)  # the Claude Code mod's caches are ready before its first request
    except Exception:  # noqa: BLE001
        pass


def serve(backend, handler, parsed, method="GET") -> bool:
    path = parsed.path
    if not (path.startswith(("/api/ui/", "/api/nightshift/", "/api/apps/pdf/")) or path == "/api/apps"):
        return False
    from .web_backend import _json_response, _read_json_body
    if path.startswith("/api/ui/scroll/download/") and method == "GET":
        from .neyvia_scroll import download
        download(backend.root, handler, parsed)
        return True
    if path == "/api/ui/remote" or path.startswith("/api/ui/remote/"):
        from .neyvia_remote import serve_http
        serve_http(backend, handler, parsed, method)
        return True
    if path.startswith("/api/ui/devices"):
        from .neyvia_devices import bind_peer_backend
        bind_peer_backend(backend, handler)
    if path.startswith("/api/ui/mobile-preview/"):
        # A phone preview page: its own token is the capability, the page runs sandboxed.
        from .neyvia_mobile_studio import serve_preview
        serve_preview(backend.root, handler, parsed, method)
        return True
    if path.startswith("/api/ui/artifact/") and method == "GET":
        # An HTML artifact in the artifact pane: its own token is the capability, the page runs sandboxed.
        from .neyvia_panes import serve_artifact
        serve_artifact(backend.root, handler, parsed)
        return True
    if path in {"/api/ui/browser", "/api/ui/browser/runtime"}:
        from .neyvia_browser import serve_http
        serve_http(backend, handler, parsed, method)
        return True
    if path.startswith("/api/ui/claude-code/mod/"):
        from .claude_code_host import serve_http  # the Claude Code mod: its own fast path (cached session, no per-request setup)
        serve_http(backend, handler, parsed, method)
        return True
    session = backend.authenticated_session(handler)
    if not session:
        _json_response(handler, 401, {"ok": False, "loginRequired": True})
        return True
    from .source_marketplace import authorize_app
    try:
        authorize_app(backend, handler)
    except ValueError as exc:
        _json_response(handler, 403, {"ok": False, "error": str(exc)})
        return True
    if (method == "POST" or path in {"/api/ui/approvals", "/api/ui/prove/promises", "/api/ui/attention", "/api/ui/attention/settings", "/api/ui/sidebar",
                                       "/api/ui/files/raw", "/api/ui/devices/raw", "/api/ui/panes/terminal", "/api/ui/panes/artifacts", "/api/nightshift/recap_seen"}) and str(session.get("username") or "").casefold() != backend.username.casefold():
        _json_response(handler, 403, {"ok": False, "error": "The PC owner's account is required"})
        return True
    if str(session.get("username") or "").casefold() != backend.username.casefold():
        from .connected_sessions.api import private_check
        from .cue_memory import private_sessions
        check = private_check(backend, private_sessions(backend.root, str(session.get("username") or "")))
        if any(check(value) for values in parse_qs(parsed.query).values() for value in values):
            _json_response(handler, 403, {"ok": False, "code": "memory_owner_required",
                                          "error": "This chat received another account\u2019s private memory."})
            return True
    from .program_commands import NAMES_ITS_OWN_FOLDER, POSTS_BY_BODY, program_may_post
    # A program on this PC, such as an agent's own script, never answers for the person or widens what may run.
    program = method == "POST" and not from_person(handler)
    if program and path not in POSTS_BY_BODY and not program_may_post(path, {}):
        _json_response(handler, 403, PERSON_REQUIRED)
        return True
    if (method == "POST" and path in {"/api/ui/tools/call", "/api/ui/tools/preflight"}
            and handler.headers.get("X-Neyvia-Agent-Binding") is not None):
        from .neyvia_agent_ingress import serve_bound
        return serve_bound(backend, handler, preflight=path.endswith("/preflight"))
    if path == "/api/ui/agentview" or path.startswith("/api/ui/agentview/"):
        from .neyvia_agentview import serve_http
        serve_http(backend, handler, parsed, method)
        return True
    if path == "/api/ui/cua" or path.startswith("/api/ui/cua/"):
        from .neyvia_cua import serve_http
        serve_http(backend, handler, parsed, method)
        return True
    if path.startswith("/api/ui/dictation/"):
        # Raw audio bodies (16 kHz mono 16-bit PCM), proxied to the local speech engine.
        from .neyvia_dictation import serve_http
        serve_http(backend, handler, parsed, method)
        return True
    if path in {"/api/ui/landing-clips", "/api/ui/landing-clips/file"}:
        # Demo clips recorded when a change lands (merge desk Accept, a release), shown in the landing's chat.
        from .landing_clips import serve_http
        serve_http(backend, handler, parsed, method)
        return True
    if path in {"/api/ui/voice/speak", "/api/ui/voice/round"}:
        # Talk mode: the reply read aloud by the computer's own voice (audio/wav), and each round's timings.
        from .voice_reply import serve_http
        serve_http(backend, handler, parsed, method)
        return True
    if path == '/api/apps/pdf/raster' and method == 'POST':
        # Raw PDF bytes use the same authenticated owner boundary as tools.
        # Handle before the JSON-body parser; no network or path lookup here.
        try:
            from .neyvia_pdf_api import serve_raster
            serve_raster(handler, parsed)
        except (ValueError, RuntimeError, ImportError) as exc:
            _json_response(handler, 400, {'ok': False, 'error': str(exc)})
        return True
    bind_backend(backend)
    bus = bus_for(backend.root)
    try:
        body = _read_json_body(handler) if method == "POST" else {}
        if program and not program_may_post(path, body):
            _json_response(handler, 403, PERSON_REQUIRED)
            return True
        from .caller_paths import elsewhere_refusal, on_other_server
        # Compared with this folder below; only looking at one on another computer signs in there.
        if on_other_server(body.get("_expectedStateRoot"), lambda: [backend.root, backend.root.resolve()]):
            _json_response(handler, 409, {"ok": False, "error": "This request is meant for a different Neyvia folder."})
            return True
        if not from_person(handler) and not path.startswith(NAMES_ITS_OWN_FOLDER):
            refused = elsewhere_refusal(backend.root, path, body) or elsewhere_refusal(backend.root, path, parse_qs(parsed.query))
            if refused:
                _json_response(handler, 400, {"ok": False, "code": "outside_project", "error": refused, "message": refused})
                return True
        if path in {"/api/ui/settings", "/api/ui/settings/setup"}:
            from .neyvia_settings import handle_command
            command = {
                ("/api/ui/settings", "GET"): "settings_get_command",
                ("/api/ui/settings", "POST"): "settings_update_command",
                ("/api/ui/settings/setup", "POST"): "settings_setup_command",
            }.get((path, method))
            if command is None:
                raise ValueError("Unsupported Settings request")
            result = handle_command(backend, command, body)
            if str(session.get("username") or "").casefold() != backend.username.casefold():
                from .neyvia_settings import for_member
                result = for_member(result)
            _json_response(handler, 200, {"ok": True, "data": result})
            return True
        elif path == "/api/ui/devices/raw" and method == "GET":
            from .neyvia_devices import serve_raw
            serve_raw(backend.root, handler, parsed)
            return True
        if path == "/api/apps/pdf/file" and method == "GET":
            from .local_caller import asked_by_person
            from .neyvia_pdf_api import serve_file
            owner = str(session.get("username") or "").casefold() == backend.username.casefold()
            with asked_by_person(owner and from_person(handler)):
                serve_file(backend.root, handler, parsed)
            return True
        if path == "/api/ui/desk/file" and method == "GET":
            from .app_desks import serve_picture
            serve_picture(backend.root, handler, parsed)
            return True
        if path == "/api/ui/files/raw" and method == "GET":
            from .local_caller import asked_by_person
            from .neyvia_files_tools import serve_raw
            with asked_by_person(from_person(handler)):
                serve_raw(backend.root, handler, parsed)
            return True
        if path == "/api/ui/image-file" and method == "GET":
            from .neyvia_image_tools import serve_file
            serve_file(workspace_for(backend.root), handler, parsed)
            return True
        if path == "/api/ui/panes/terminal" and method == "GET":
            from .neyvia_panes import stream_terminal
            stream_terminal(handler, parsed)
            return True
        if path == "/api/ui/panes/artifacts" and method == "GET":
            from .neyvia_panes import stream_artifacts
            stream_artifacts(backend.root, handler, parsed)
            return True
        if path == "/api/ui/team/capture" and method == "GET":
            # A frame or contact sheet of a team artifact (team_room.py), for the Team card and the Team pane.
            from .team_tools import serve_capture
            serve_capture(workspace_for(backend.root, backend).bus.root, handler, parsed)
            return True
        if path == "/api/ui/preview/file" and method == "GET":
            # A before/after capture or demo clip the project preview made (plan 41, project_preview.py).
            from .project_preview import serve_file
            serve_file(backend.root, handler, parsed)
            return True
        if path == "/api/ui/events" and method == "GET":
            if (parse_qs(parsed.query).get("poll") or [""])[0] == "1":
                cursor = int((parse_qs(parsed.query).get("cursor") or ["0"])[0])
                if cursor < 0:
                    raise ValueError("cursor must be nonnegative")
                if not cursor and _is_page(handler):
                    cursor = bus.near_the_newest()
                bus.number_after(cursor)
                rows = _events_after(bus, cursor, _visible_events(backend, session))
                _json_response(handler, 200, {"ok": True, "data": {"events": rows}})
                return True
            stream(bus, handler, parsed, _visible_events(backend, session))
            return True
        if path == "/api/ui/autopilot":
            from .neyvia_autopilot import request
            if str(session.get("username") or "").casefold() != backend.username.casefold():
                _json_response(handler, 403, {"ok": False, "error": "The PC owner's account is required"})
                return True
            if body.get("_expectedStateRoot") and Path(body["_expectedStateRoot"]).resolve() != backend.root.resolve():
                _json_response(handler, 409, {"ok": False, "error": "Autopilot belongs to another workspace"})
                return True
            query = parse_qs(parsed.query)
            operation = body.get("operation", "start") if method == "POST" else "get" if query.get("runId") else "list"
            arguments = {k: v for k, v in body.items() if k not in {"operation", "_expectedStateRoot"}}
            if method == "GET" and query.get("runId"):
                arguments["runId"] = query["runId"][0]
            if method == "POST":
                arguments["background"] = True
            result = request(backend, operation, arguments, owner=from_person(handler))
        elif path == "/api/ui/workflows":  # reusable one-click pipelines (plan 33 T8): the chat's Workflow panel
            from .neyvia_workflows import request as workflow_request
            if str(session.get("username") or "").casefold() != backend.username.casefold():
                _json_response(handler, 403, {"ok": False, "error": "The PC owner's account is required"})
                return True
            query = parse_qs(parsed.query)
            if method == "GET":
                operation = "run_get" if query.get("runId") else "get" if query.get("id") else "runs" if query.get("sessionId") or query.get("scope", [""])[0] == "runs" else "list"
                arguments = {key: values[0] for key, values in query.items() if key in {"runId", "id", "sessionId", "limit"}}
                if "limit" in arguments:
                    arguments["limit"] = int(arguments["limit"])
            else:
                operation = str(body.get("operation") or "run")
                arguments = {k: v for k, v in body.items() if k != "operation"}
            result = workflow_request(backend, operation, arguments, owner=from_person(handler))
        elif path in {"/api/ui/outputs", "/api/ui/navigation"}:
            from .neyvia_outputs import COMMANDS, call, failure
            expected = body.get("_expectedStateRoot")
            if expected and Path(expected).resolve() != backend.root.resolve():
                result = failure("conflict", "The output service belongs to a different workspace")
            elif path == "/api/ui/navigation" and method == "POST":
                result = call(workspace_for(backend.root, backend), "app.open", body)
            elif path == "/api/ui/outputs":
                query = parse_qs(parsed.query)
                args = {key: value[0] for key, value in query.items()} if method == "GET" else body.get("args", {})
                if method == "GET":
                    for key in ("limit", "offset"):
                        if key in args:
                            args[key] = int(args[key])
                op = "list" if method == "GET" else body.get("op")
                if "artifact_" + str(op) + "_command" not in COMMANDS:
                    raise ValueError("Choose publish, list, get or open")
                result = call(workspace_for(backend.root, backend), "artifact." + op, args)
            else:
                raise ValueError("Use POST to open an app")
            if result.get("ok") is False:
                _json_response(handler, 409 if result.get("status") == "conflict" else 404 if result.get("status") == "missing" else 400,
                               {"ok": False, "error": result.get("error"), "data": result})
                return True
        elif path == "/api/ui/sidebar":
            from .neyvia_sidebar import handle_command
            if method == "GET":
                query = parse_qs(parsed.query)
                body = {key: int(query[key][0]) for key in ("limit", "offset") if key in query}
                if "query" in query: body["query"] = query["query"][0]
                command = "sidebar_state_command"
            else:
                command = body.get("command", "sidebar_state_command")
            result = handle_command(backend, command, body)
        elif path == "/api/ui/voice/commands" and method == "GET":
            from .neyvia_voice import catalog
            result = catalog()
        elif path == "/api/ui/voice" and method == "POST":
            from .neyvia_voice import COMMANDS, handle_command
            expected = body.get("_expectedStateRoot")
            if expected and Path(expected).resolve() != backend.root.resolve():
                _json_response(handler, 409, {"ok": False, "error": "Voice service belongs to a different workspace"})
                return True
            command = body.get("command", "voice_command_command")
            if command not in COMMANDS:
                raise ValueError("Unknown voice command")
            result = handle_command(backend, command, body, owner=from_person(handler))
        elif path == "/api/ui/ack" and method == "POST":
            result = bus.ack(body, str(session.get("username")) + ":" + str(body.get("clientId") or "default"))
        elif path == "/api/ui/pending-pane" and method == "GET":
            result = {"event": bus.pending_pane()}
        elif path == "/api/ui/pending-pane" and method == "POST":
            if not body.get("attachmentId"):
                raise ValueError("A renderer attachment id is required")
            result = {"event": bus.pending_pane(body["attachmentId"])}
        elif path == "/api/ui/state" and method == "GET":
            # The rest of the state holds every chat's plan, goals and helper tasks: the owner's. The window reads this part.
            owner = str(session.get("username") or "").casefold() == backend.username.casefold()
            result = bus.snapshot(window_only=not owner or parse_qs(parsed.query).get("view") == ["window"])
        elif path == "/api/ui/turn-records" and method == "GET":
            # Per-turn CL records, one chat at a time; a task's value only when named.
            query = {key: values[0] for key, values in parse_qs(parsed.query).items()}
            conversation = query.get("conversation") or ""
            if not conversation:
                raise ValueError("A conversation is required")
            result = ({"record": bus.get_turn_record(query.get("kind", ""), conversation, query["task"])}
                      if query.get("task") else {"records": bus.turn_records(conversation)})
        elif path == "/api/ui/approvals" and method == "GET":
            from .shown_text import shown_all
            with bus.connect() as db:
                approvals = [(row["key"][9:], json.loads(row["value"])) for row in db.execute("SELECT key,value FROM state WHERE key LIKE 'approval:%'")]
            history = (parse_qs(parsed.query).get("includeResolved") or [""])[0] == "1"
            # An answered request whose yes was used up, or whose answer the person took back, waits for nobody.
            result = {"requests": [{"id": identity, "status": "approved" if bus.get("grant:" + row["key"], False) else
                                   "denied" if bus.get("denied:" + row["key"], False) else "answered" if row.get("resolvedAt") else "pending",
                                   **{key: shown_all(row.get(key)) for key in ("description", "details")}}
                                   for identity, row in approvals if history or not (row.get("resolvedAt") or bus.get("grant:" + row["key"], False) or bus.get("denied:" + row["key"], False))]}
        elif path == "/api/ui/analytics" and method == "GET":
            from .neyvia_analytics import report
            result = report(workspace_for(backend.root).broker())
        elif path == "/api/ui/usage" and method == "GET":
            from .usage_report import report as usage_report
            result = usage_report(backend.root, (parse_qs(parsed.query).get("range") or ["week"])[0])
        elif path == "/api/ui/agents/overview" and method == "GET":
            from .agents_overview import overview
            result = overview(workspace_for(backend.root, backend))
        elif path == "/api/ui/reports/brief" and method == "GET":
            # Plain reports: the come-back brief (what finished, failed or needs Paul since he last looked).
            from .plain_reports import brief
            from .morning_brief import build as morning
            result = {**brief(backend.root), "morning": morning(backend.root)}  # one line per chat, in one place
        elif path == "/api/ui/waiting" and method in {"GET", "POST"}:
            # Waiting on Paul (waiting_agents): presence, decisions and holds, and its settings (POST {settings}).
            from .waiting_agents import command as waiting_command
            result = waiting_command(backend.root, body if method == "POST" else {})
        elif path == "/api/ui/reports/read" and method == "POST":
            from .plain_reports import mark_read
            from .morning_brief import build as morning
            result = mark_read(backend.root, str(body.get("sessionId") or ""), bool(body.get("all")))
            if isinstance(result, dict):
                result = {**result, "morning": morning(backend.root)}
        elif path == "/api/ui/attention" and method == "GET":
            from .neyvia_notify import notifier
            query = parse_qs(parsed.query)
            result = notifier(backend.root).feed(query.get("since", [0])[0], int(query.get("limit", [500])[0]),
                                                 after=query.get("after", [None])[0], epoch=query.get("epoch", [""])[0])
            _json_response(handler, 200, result)
            return True
        elif path == "/api/ui/attention/read" and method == "POST":
            from .neyvia_notify import notifier
            result = notifier(backend.root).read(body)
            _json_response(handler, 200, result)
            return True
        elif path == "/api/ui/attention/phone-setup" and method == "POST":
            from .neyvia_notify import notifier
            # "Not now" on the bell's connect-your-phone suggestion; phone setup stays in Settings.
            _json_response(handler, 200, {"phoneSetup": notifier(backend.root).phone_setup(dismiss=True)})
            return True
        elif path == "/api/ui/attention/desktop" and method == "POST":
            from .neyvia_notify import notifier
            _json_response(handler, 200, notifier(backend.root).desktop_claim(body))
            return True
        elif path == "/api/ui/attention/settings" and method in {"GET", "POST"}:
            from .neyvia_settings import get, update
            service = workspace_for(backend.root)
            saved = (get(service) if method == "GET" else
                     update(service, {"notifications": body.get("settings", body.get("notifications", {}))}, body.get("expectedRevision")))
            result = {"settings": saved["settings"]["notifications"], "revision": saved["revision"]}
            _json_response(handler, 200, result)
            return True
        elif path == "/api/ui/program" and method == "GET":
            if str(session.get("username") or "").casefold() != backend.username.casefold():
                _json_response(handler, 403, {"ok": False, "error": "The PC owner account is required"})
                return True
            from .program_tools import read_receipt
            result = read_receipt(backend.root, parse_qs(parsed.query).get("runId", [""])[0])
        elif path == "/api/ui/prove/promises":
            from .prove.promises import screen
            result = screen(backend.root, parse_qs(parsed.query).get("project", [""])[0], body if method == "POST" else None)
        elif path == "/api/ui/laya" and method == "GET":
            from .laya_ledger import report as laya_report
            result = laya_report(backend.root)
        elif path == "/api/ui/laya" and method == "POST":
            from .laya_ledger import report as laya_report
            if body.get("operation") == "forget":  # the person's own button: no chat and no tool leads here
                if not from_window(handler, body):
                    _json_response(handler, 403, {"ok": False, "error": "Only you can do this, in the Neyvia window"})
                    return True
                if body.get("everything") is not True:
                    raise ValueError('To forget what LAYA learned, send "everything": true')
                from .learning_results import forget_everything
                forgot = forget_everything(backend.root)
                result = {**laya_report(backend.root), "forgot": forgot}
            # Start or restart the backend-owned LAYA service (the pane's Start / Try again button).
            elif body.get("operation") == "restart":
                from .laya_host import restart as restart_laya
                restart_laya(backend.root)
                result = laya_report(backend.root)
            else:
                raise ValueError("Use operation restart or forget")
        elif path == "/api/ui/harness-mods/catalog" and method == "GET":
            from .claude_code_host import catalog_tools
            result = {"tools": catalog_tools(backend.root)}
        elif path == "/api/ui/harness-mods/tool" and method == "POST":
            from .harness_mod_sessions import tool_request
            from .mod_call_lanes import within
            result = within(body, lambda: tool_request(backend, body, user=str(session["username"])), who=str(body.get("session") or ""))
        elif path == "/api/ui/harness-mods/session" and method == "POST":
            from .harness_mod_sessions import request as pack_session
            result = pack_session(backend, body, user=str(session["username"]))
        elif path == "/api/ui/harness-mods":
            from .harness_mods import catalog, install, remove, update_installed
            action = body.get("action", "list") if method == "POST" else "list"
            if action == "list":
                result = catalog()
                update = bus.get("harnessModsUpdate", {}) or {}
                errors = {row.get("harness"): row.get("error") for row in update.get("updates", []) if not row.get("ok")}
                for row in result["harnesses"]: row["updateError"] = errors.get(row["id"])
            elif action == "install": result = install(str(body.get("harness") or ""), project=body.get("project"), backend=f"http://127.0.0.1:{handler.server.server_port}")
            elif action == "remove": result = remove(str(body.get("harness") or ""), project=body.get("project"))
            elif action == "update": result = update_installed()
            else: raise ValueError("Choose list, install, remove or update")
        elif path == "/api/ui/connections":
            from .neyvia_connections import DEFINITIONS as CONNECTION_TOOLS, request as connections_request
            if method == "POST" and str(session.get("username") or "").casefold() != backend.username.casefold():
                _json_response(handler, 403, {"ok": False, "error": "The PC owner's account is required"})
                return True
            if not from_person(handler):  # a script on this PC gets what an agent's tools offer, never the person's buttons
                asked = str(body.get("operation") or "status")
                if method == "POST" and asked != "status" and "connections." + asked not in {row[0] for row in CONNECTION_TOOLS}:
                    _json_response(handler, 403, {"ok": False, "error": "Do this in Neyvia's own window or on your phone."})
                    return True
                body = {**body, "byAgent": True}
            result = connections_request(backend, workspace_for(backend.root), body, method)
        elif path == "/api/ui/runtime":
            from .neyvia_runtime import request
            result = request(workspace_for(backend.root), body, method)
        elif path == "/api/ui/parallel" and method in {"GET", "POST"}:
            from .neyvia_parallel import call
            query = parse_qs(parsed.query)
            operation = body.get("operation", "state") if method == "POST" else "state"
            args = {k: v for k, v in body.items() if k not in {"operation", "approved"}} if method == "POST" else ({"run": query["run"][0]} if query.get("run") else {})
            owner = from_person(handler) and str(session.get("username") or "").casefold() == backend.username.casefold()
            result = call(workspace_for(backend.root, backend), "parallel." + operation, args,
                          owner_approved=owner and method == "POST" and operation == "finish" and body.get("approved") is True,
                          pane=method == "GET", owner=owner, asks=not owner)  # a script's start is put before the person too
        elif path == "/api/ui/team" and method in {"GET", "POST"}:
            # A live team's board for the in-chat Team card and the Team pane; POST is Paul's note or close.
            from .team_tools import ui_request as team_request
            result = team_request(backend, parse_qs(parsed.query), body if method == "POST" else {}, method,
                                  str(session.get("username") or "").casefold() == backend.username.casefold())
        elif path == "/api/ui/mission-timeline" and method == "GET":
            from .mission_timeline import http as mission_timeline
            result = mission_timeline(backend.root, parse_qs(parsed.query))
        elif path in {"/api/ui/changes", "/api/ui/day-summary"} and method in {"GET", "POST"}:
            # Today's changes, scoped undo (track lane) and the morning/evening summary; file paths, so owner only.
            if str(session.get("username") or "").casefold() != backend.username.casefold():
                _json_response(handler, 403, {"ok": False, "error": "The PC owner's account is required"})
                return True
            if path == "/api/ui/changes":
                from .change_history import http as change_history
                result = change_history(backend, method, parse_qs(parsed.query), body)
            else:
                from .day_summary import http as day_summary
                result = day_summary(backend, method, parse_qs(parsed.query), body)
        elif path == "/api/ui/comments" and method in {"GET", "POST"}:
            from .neyvia_comments import call
            query = parse_qs(parsed.query)
            args = {key: values[0] for key, values in query.items()} if method == "GET" else {key: value for key, value in body.items() if key != "op"}
            if method == "GET":
                for key in ("limit", "offset"):
                    if key in args:
                        args[key] = int(args[key])
                if "includeDeleted" in args:
                    if args["includeDeleted"] not in {"0", "1"}:
                        raise ValueError("includeDeleted must be 0 or 1")
                    args["includeDeleted"] = args["includeDeleted"] == "1"
            from .connected_sessions.authors import http_sender, sender_scope
            with sender_scope(http_sender(handler.headers, str(session.get("username") or ""))):
                result = call(workspace_for(backend.root, backend), "comments." + (body.get("op", "") if method == "POST" else "list"), args,
                              source="ui" if from_person(handler) else "agent")
        elif path == "/api/ui/conductor":
            from .neyvia_conductor import request
            query = parse_qs(parsed.query)
            operation = body.get("operation", "list") if method == "POST" else "get" if query.get("id") else "list"
            if method == "GET":
                body = {"id": query["id"][0]} if query.get("id") else {key: int(query[key][0]) for key in ("offset", "limit") if query.get(key)}
            result = request(backend.root, operation, body)
        elif path == "/api/ui/missions":
            from .neyvia_missions import call
            from .nightshift import nightshift_for
            operation = body.get("operation") if method == "POST" else "list"
            if operation not in {"list", "create", "control"}:
                raise ValueError("Use a mission create or control operation")
            result = call(nightshift_for(backend.root, backend), "mission." + operation, body)
        elif path == "/api/ui/manuals" and method == "GET":
            from .neyvia_manuals import index
            result = index(backend.root / ".neyvia")
        elif path == "/api/ui/lab" and method == "GET":
            from .neyvia_lab_board import state
            result = state(backend.root)
        elif path == "/api/ui/atlas" and method in {"GET", "POST"}:
            # Idea Atlas (options engine): the map, its empty spots, judged candidates, best per region.
            from .options_engine.atlas import http as atlas_http
            result = atlas_http(backend.root, method, parse_qs(parsed.query), body)
        elif path in {"/api/ui/scroll", "/api/ui/scroll/state"} and method in {"GET", "POST"}:
            from .neyvia_scroll import call
            query = parse_qs(parsed.query)
            if body.get("_expectedStateRoot") and Path(body["_expectedStateRoot"]).resolve() != backend.root.resolve():
                _json_response(handler, 409, {"ok": False, "error": "Scroll Study belongs to another workspace"})
                return True
            operation = body.get("operation", "state") if method == "POST" else "state"
            args = {k: v for k, v in body.items() if k not in {"operation", "_expectedStateRoot"}} if method == "POST" else ({"pack": query["pack"][0]} if query.get("pack") else {})
            result = call(workspace_for(backend.root, backend), "scroll." + operation, args)
        elif path == "/api/ui/evolver" and method in {"GET", "POST"}:
            from .neyvia_evolver import call, MUTATING_TOOLS
            query = parse_qs(parsed.query)
            if body.get("_expectedStateRoot") and Path(body["_expectedStateRoot"]).resolve() != backend.root.resolve():
                _json_response(handler, 409, {"ok": False, "error": "Evolver belongs to another workspace"})
                return True
            operation = body.get("operation", "state") if method == "POST" else "state"
            if "evolver." + operation in MUTATING_TOOLS:
                from .neyvia_browser import trusted_origin
                if not trusted_origin(handler):
                    _json_response(handler, 403, {"ok": False, "error": "Model evolution requires a trusted app origin"})
                    return True
            args = {key: value for key, value in body.items() if key not in {"operation", "_expectedStateRoot"}} if method == "POST" else ({"domain": query["domain"][0]} if query.get("domain") else {})
            result = call(backend.root, "evolver." + operation, args)
        elif path == "/api/ui/app-state" and method == "POST":
            from .neyvia_pdf_tools import report_pdf_state
            if body.get("app") in {"game-dev", "godot", "unity", "roblox", "asset-checks", "playtest"}:
                from .neyvia_gamedev import report_state
                result = report_state(backend.root, body.get("state"), str(body.get("clientId") or "default"))
            elif body.get("app") in {"unity-desk", "roblox-desk", "security", "decompile"}:
                from .app_desks import report_state
                result = report_state(backend.root, body.get("app"), body.get("state"), str(body.get("clientId") or "default"))
            elif body.get("app") == "image-studio":
                from .neyvia_image_tools import report_state
                result = report_state(workspace_for(backend.root), body.get("state"), str(body.get("clientId") or "default"))
            elif body.get("app") == "mobile-studio":
                from .neyvia_mobile_studio import report_state
                result = report_state(workspace_for(backend.root), body.get("state"), str(body.get("clientId") or "default"))
            elif body.get("app") == "pdf":
                result = report_pdf_state(backend.root, body.get("state"), str(body.get("clientId") or "default"))
            elif body.get("app") == "visibility":
                from .neyvia_browser import trusted_origin
                if not trusted_origin(handler):
                    raise ValueError("Visible-state reports require the owner UI origin")
                from .ui_visibility import report_state
                result = report_state(backend.root, body.get("state"), str(body.get("clientId") or "default"))
            elif body.get('app') == 'shell':
                from .cl.fixcl4_render_effects import report_state
                result = report_state(backend.root, body.get('state'), str(body.get('clientId') or 'default'))
            elif body.get("app") == "browser":
                from .neyvia_browser import report_state
                result = report_state(backend.root, body.get("state"), str(body.get("clientId") or "default"))
            else:
                raise ValueError("Unknown app state")
        elif path == "/api/ui/devices" and method == "POST":
            from .neyvia_devices import call_devices, end_sign_ins
            result = call_devices(backend.root, str(body.get("op") or ""), body.get("args") or {}, source="ui" if from_person(handler) else "model")
            if str(body.get("op") or "").removeprefix("neyvia.devices.") in {"revoke", "pair.cancel"}:
                end_sign_ins(backend, body["args"]["device"])
        elif path == "/api/ui/image-studio" and method in {"GET", "POST"}:
            # The Image Studio screen's user side: the same functions as neyvia.image.* (generate, edit, inpaint, hill climb, assets, 3D).
            from .neyvia_image_studio import call_ui
            if body.get("_expectedStateRoot") and Path(body["_expectedStateRoot"]).resolve() != backend.root.resolve():
                _json_response(handler, 409, {"ok": False, "error": "Image Studio belongs to another workspace"})
                return True
            if body.get("op") == "approve" and not from_person(handler):
                _json_response(handler, 403, {"ok": False, "error": "Answer this in Neyvia's own window or on your phone."})
                return True
            result = call_ui(workspace_for(backend.root, backend), str(body.get("op") or "state") if method == "POST" else "state", body.get("args") or {},
                             person=from_person(handler))
            if result.get("ok") is False:
                _json_response(handler, 400, {"ok": False, "error": result.get("error") or result.get("status"), "data": result})
                return True
        elif path in {"/api/ui/notes", "/api/ui/files"} and method == "POST":
            # The Notes and Files apps' user side: the same functions as neyvia.notes.* / neyvia.files.*.
            from .neyvia_files_tools import call_files
            from .neyvia_notes_tools import call_notes
            call = call_notes if path == "/api/ui/notes" else call_files
            result = call(backend.root, str(body.get("op") or ""), body.get("args") or {}, source="ui" if from_person(handler) else "model")
            if result.get("ok") is False:
                _json_response(handler, 409 if result.get("status") == "conflict" else 400,
                               {"ok": False, "error": result.get("error") or result.get("status"), "data": result})
                return True
        elif path == "/api/ui/panes" and method == "POST":
            # The file, artifact and terminal panes (pane.show): editor, sandboxed artifacts, live terminals.
            from .neyvia_browser import trusted_origin
            # A program (an agent's script) may see which terminals run; opening one or a file would pass its chat's limits.
            if not (trusted_origin(handler) if body.get("op") == "terminal.list" else from_person(handler)):
                _json_response(handler, 403, {"ok": False, "error": "Files and terminals open only from the Neyvia window"})
                return True
            from .neyvia_panes import call_panes
            result = call_panes(backend.root, str(body.get("op") or ""), body.get("args") or {})
            if result.get("ok") is False:
                _json_response(handler, 409 if result.get("status") == "conflict" else 404 if result.get("status") == "missing" else 400,
                               {"ok": False, "error": result.get("error") or result.get("status"), "data": result})
                return True
        elif path == "/api/ui/preview" and method == "POST":
            # A chat's project preview (plan 41): dev-server proxy, point and ask, feel, before/after, demo clips.
            # The chat's folder and output come from the broker, never from the body; the page's origin from the request.
            from .connected_sessions.broker import broker_for
            from .project_preview import broker_binding, call as call_preview
            result = call_preview(backend.root, str(body.get("op") or ""), body.get("args") or {},
                                  binding=broker_binding(broker_for(backend.root, backend), handler.server.server_address[1]),
                                  origin=handler.headers.get("Origin") or "{0.scheme}://{0.netloc}".format(urlparse(handler.headers.get("Referer") or "")))
        elif path == "/api/ui/approve" and method == "POST":
            result = workspace_for(backend.root, backend).approve(str(body.get("id") or ""))
        elif path == "/api/ui/decline" and method == "POST":
            result = workspace_for(backend.root).decline(str(body.get("id") or ""))
        elif path == "/api/ui/jbheaven/read" and method == "POST":
            from .neyvia_browser import trusted_origin
            from .neyvia_jbheaven import READS, call as jbheaven_call
            if not trusted_origin(handler):
                _json_response(handler, 403, {"ok": False, "error": "Workshop reads require the owner shell"})
                return True
            operation = str(body.get("operation") or "")
            name = "jbheaven." + operation
            arguments = body.get("arguments") or {}
            if name not in READS or not isinstance(arguments, dict):
                raise ValueError("Choose a read-only JBHEAVEN workshop operation")
            result = jbheaven_call(workspace_for(backend.root, backend), name, arguments)
        elif path == "/api/ui/jbheaven/action" and method == "POST":
            from .neyvia_browser import trusted_origin
            from .neyvia_jbheaven import DEFINITIONS, call as jbheaven_call
            from jsonschema import Draft202012Validator
            if not handler.headers.get("Sec-Fetch-Site") or not trusted_origin(handler):
                _json_response(handler, 403, {"ok": False, "error": "Workshop actions require the owner shell"})
                return True
            operation = str(body.get("operation") or "")
            name = "jbheaven." + operation
            if operation not in {"graph.save", "alphabet.save", "graph.run"}:
                raise ValueError("Choose a JBHEAVEN workshop action")
            arguments = body.get("arguments")
            if not isinstance(arguments, dict):
                raise ValueError("Workshop arguments must be an object")
            _, _, properties, required = next(row for row in DEFINITIONS if row[0] == name)
            schema = {"type": "object", "properties": properties, "required": required,
                      "additionalProperties": False}
            error = next(Draft202012Validator(schema).iter_errors(arguments), None)
            if error is not None:
                raise ValueError("Workshop action arguments do not match the tool schema")
            result = jbheaven_call(workspace_for(backend.root, backend), name, arguments)
        elif path == "/api/ui/tools/call" and method == "POST":
            if body.get("_expectedStateRoot") and Path(body["_expectedStateRoot"]).resolve() != backend.root.resolve():
                _json_response(handler, 409, {"ok": False, "error": "Tool service belongs to another workspace"})
                return True
            name = str(body.get("tool") or "")
            if name == "neyvia.cl" or name.startswith("neyvia.browser.") or name == "neyvia.perception.observe" and (body.get("arguments") or {}).get("source", {}).get("tabId"):
                from .neyvia_browser import trusted_origin
                if not trusted_origin(handler):
                    _json_response(handler, 403, {"ok": False, "error": "CL and browser tools require the configured owner shell"})
                    return True
            if not name.startswith("neyvia."):
                raise ValueError("Choose a neyvia.* tool")
            # Which agent chat a worker serves (neyvia_ui_client sends NEYVIA_CHAT_ID like the browser
            # bridge does): a label for the agent view and Paul's Browsing setting, never more authority.
            from .neyvia_agentview import AGENT_CLIENT
            agent = body.get("_agent")
            agent_token = (AGENT_CLIENT.set({k: str(agent[k])[:160] for k in ("app", "chatId", "title") if agent.get(k)})
                           if isinstance(agent, dict) and agent.get("chatId") else None)
            try:
                if name.startswith("neyvia.memory."):
                    # The plugin's agent memory: the chat's folder (sent by the plugin) and the signed-in owner scope it.
                    from .neyvia_memory_tools import agent_call
                    result = agent_call(backend, str(session.get("username") or backend.username), name,
                                        body.get("arguments") or {}, project=body.get("project"), source_id="plugin")
                else:
                    from .neyvia_cl import call_owner
                    from .tool_receipts import window_reads
                    # CL keeps its own record of what it ran, which points at the receipts; a plain tool call does not.
                    with window_reads(name != "neyvia.cl" and not body.get("_dispatch") and from_window(handler, body)):
                        result = call_owner(workspace_for(backend.root, backend), name,
                            body.get("arguments") or {}, session=session, owner=backend.username,
                            person=person_request(handler, body), dispatch=body.get("_dispatch"))
            finally:
                if agent_token is not None:
                    AGENT_CLIENT.reset(agent_token)
        elif path == "/api/ui/tools" and method == "GET":
            # The neyvia.* catalog with schemas, for the Claude Code plugin's MCP server (plugins/neyvia).
            from .native_tools import NativeToolRegistry
            result = {"tools": [{"name": row["name"], "description": row["description"], "inputSchema": row["inputSchema"],
                                 "mutability": row.get("mutability_class"), "available": row["available"]}
                                for row in NativeToolRegistry(backend.root).list_tools(include_schemas=True, prefix="neyvia.")]}
        elif path == "/api/ui/claude-code/report" and method == "POST":
            from .claude_code_mods import record_report
            result = record_report(bus, body)
        elif path == "/api/ui/tools/preflight" and method == "POST":
            from .neyvia_image_approval import preflight
            name = str(body.get("tool") or "").removeprefix("neyvia.")
            result = preflight(workspace_for(backend.root), name, body.get("arguments") or {}) or {"ok": True, "ready": True}
        elif path == "/api/ui/desk" and method == "GET":
            from .app_desks import desk
            result = desk(backend.root, (parse_qs(parsed.query).get("app") or [""])[0])
        elif path == "/api/ui/desk" and method == "POST":
            # A button on an app screen: only the Neyvia window itself (not an agent client) may press it.
            from .neyvia_browser import trusted_origin
            if body.get("_agent") or not handler.headers.get("Sec-Fetch-Site") or not trusted_origin(handler):
                _json_response(handler, 403, {"ok": False, "error": "App buttons work from the Neyvia window; agents use the app's tools"})
                return True
            from .app_desks import act
            result = act(workspace_for(backend.root, backend), str(body.get("app") or ""), str(body.get("verb") or ""),
                         body.get("arguments") or {})
        elif path == "/api/apps" and method == "GET":
            from .neyvia_voice import app_registry
            result = app_registry()
        elif path.startswith("/api/nightshift/"):
            from .neyvia_nightshift import for_program, is_the_persons
            from .nightshift import nightshift_for
            action = path.rsplit("/", 1)[1]
            if method == "GET" and action == "tasks":
                body = {key: values[-1] for key, values in parse_qs(parsed.query).items() if key in {"cursor", "limit"}}
            if method == "POST" and is_the_persons(action, body) and not from_person(handler):
                result = for_program(backend, action, body)
            else:
                result = nightshift_for(backend.root, backend).request(action, body, method)
        else:
            _json_response(handler, 404, {"ok": False, "error": "Unknown UI API route"})
            return True
        if str(session.get("username") or "").casefold() != backend.username.casefold():
            from .connected_sessions.api import without_private_chats
            result = without_private_chats(backend, str(session.get("username") or ""), result)
        ok = result.get("ok", True) if path in {"/api/ui/tools/call", "/api/ui/sidebar"} else True
        _json_response(handler, 200, {"ok": ok, "data": result,
                                     **({"error": result.get("error") or result.get("status")} if not ok else {})})
    except (ValueError, KeyError, TypeError) as exc:
        output_error = path in {"/api/ui/outputs", "/api/ui/navigation"}
        _json_response(handler, 400 if output_error else getattr(exc, "status", 400),
                       {"ok": False, "error": str(exc), **({"data": {"ok": False, "status": getattr(exc, "status", "invalid"), "error": str(exc)}} if output_error else {})})
    except (BrokenPipeError, ConnectionAbortedError, ConnectionResetError):
        pass
    except Exception as exc:
        from .connected_sessions.broker import ConnectedError
        refused = isinstance(exc, PermissionError) and exc.errno is None  # said by Neyvia, not by the disk
        _json_response(handler, exc.status if isinstance(exc, ConnectedError) else 403 if refused else 500,
                       {"ok": False, "error": str(exc)[:500], **({"code": exc.code} if isinstance(exc, ConnectedError) else {})})
    return True


# Notices, questions to approve and work left running quote the chats they came from. Their lists answer only the owner.
_OWNER_EVENTS = ("attention.", "approval.", "autopilot.", "cua.approval")


def _visible_events(backend, session):
    """What another person's account may see of the live events, or None for the owner, who sees them all."""
    account = str(session.get("username") or "")
    if account.casefold() == backend.username.casefold():
        return None
    from .connected_sessions.api import names_private_chat, private_check
    from .cue_memory import private_sessions

    def visible(rows):
        from .neyvia_settings import for_member
        check = private_check(backend, private_sessions(backend.root, account))
        rows = [{**row, "payload": for_member(row["payload"])} if row["action"] == "settings.changed" else row for row in rows]
        return [row for row in rows if not row["action"].startswith(_OWNER_EVENTS) and not names_private_chat(check, row["payload"])]
    return visible


def _is_page(handler):
    """A browser or Neyvia's window reads this. One that never followed this PC says cursor 0, and starts near the newest
    event; a program that says 0 (a script, an agent, another PC) means the beginning and gets it."""
    from .local_caller import from_browser
    # On a plain http address in the home network a browser leaves out where a page's own reads come from.
    return from_browser(handler.headers) or str(handler.headers.get("User-Agent") or "").startswith("Mozilla/")


def _events_after(bus, cursor, visible):
    """The next events. The window asks on from the last one it got, so a page with nothing for it is passed over here."""
    while True:
        rows = bus.since(cursor)
        shown = visible(rows) if visible else rows
        if shown or not rows:
            return shown
        cursor = int(rows[-1]["id"])


def stream(bus, handler, parsed, visible=None):
    from .connected_sessions.api import _client_gone
    from .web_backend import _apply_security_headers, _send_cors_headers
    query = parse_qs(parsed.query)
    cursor = int(handler.headers.get("Last-Event-ID") or (query.get("cursor") or ["0"])[0])
    if cursor < 0:
        raise ValueError("cursor must be nonnegative")
    if not cursor and _is_page(handler):
        cursor = bus.near_the_newest()  # before the answer: what happens from then on is delivered
    bus.number_after(cursor)
    handler.send_response(200)
    handler.send_header("Content-Type", "text/event-stream")
    handler.send_header("Cache-Control", "no-cache, no-transform")
    handler.send_header("Connection", "keep-alive")
    handler.send_header("X-Accel-Buffering", "no")
    _send_cors_headers(handler)
    _apply_security_headers(handler)
    handler.end_headers()
    handler.wfile.write(b": connected\n\n")
    handler.wfile.flush()
    heartbeat = time.monotonic()
    with bus.receiver(lambda: not _client_gone(handler)):
        while not _client_gone(handler):
            # Query and sleep under the notification lock: an in-process emit
            # cannot notify between an empty read and starting the wait.
            with bus.changed:
                rows = bus.since(cursor)
                if not rows:
                    bus.changed.wait(1)  # also catches separate-process emits
                    rows = bus.since(cursor)
            for row in visible(rows) if visible else rows:
                handler.wfile.write(("id: " + row["id"] + "\ndata: " + json.dumps(row) + "\n\n").encode())
            if rows:
                cursor = int(rows[-1]["id"])
            if not rows and time.monotonic() - heartbeat >= 15:
                handler.wfile.write(b": heartbeat\n\n")
                heartbeat = time.monotonic()
            handler.wfile.flush()
