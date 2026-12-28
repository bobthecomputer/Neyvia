"""Contracts: long chats keep going, say they are alive, and do not hang or scan needlessly (Paul, 21-22 Nov 2026).

- A full-access chat may change files in any role; workspace-mode Claude also runs commands and reads the web.
- Claude background work may run a day; a quiet live turn is said in the chat, and the model is told to give progress.
- Neyvia's own command tool stops a command that printed nothing and used no CPU (a hang), and refuses a recursive
  search over a whole drive or the home folder unless asked for.
- Gemini through Antigravity gets the real Neyvia pack (MCP config, global rules, skills), not a command fallback,
  and Neyvia's ACP chats mount the bound Neyvia tools.
No model call; the command checks run tiny local Python children.
"""
from __future__ import annotations

import inspect
import json
import sys
import tempfile
from pathlib import Path


def checks() -> dict[str, bool]:
    out: dict[str, bool] = cli_update_guard()

    from . import web_backend_chat as wbc
    source = inspect.getsource(wbc)
    out["full_access_any_role_edits"] = 'role == "executor" and bool(payload.get("_allowMutation"))' not in source \
        and 'if bool(payload.get("_allowMutation"))' in source and "can run only as the executor" in source

    from .external_cli_bridge import build_cli_args
    args = build_cli_args(runtime="claude-code", command="claude", prompt="Build it", mode="mission",
                          permission_mode="workspace", session_id="", resume_session=False)
    allowed = args[args.index("--allowedTools") + 1:] if "--allowedTools" in args else []
    out["workspace_runs_commands"] = all(tool in allowed for tool in ("Bash", "WebFetch", "WebSearch", "Edit"))

    from .connected_sessions import claude_stream as cs
    out["claude_background_a_day"] = cs.BACKGROUND_WAIT_SECONDS >= 24 * 3600
    out["quiet_live_turn_said"] = "_quiet_said" in inspect.getsource(cs.ClaudeRun._check_deadlines)
    from .neyvia_intent_plan import SCREEN_NOTE, SCREEN_NOTE_PLAIN, WORK_NOTE, claude_turn_args
    turn = claude_turn_args("hello", neyvia_tools=False)
    out["model_told_to_signal_progress"] = WORK_NOTE in SCREEN_NOTE and WORK_NOTE in SCREEN_NOTE_PLAIN \
        and "progress line" in WORK_NOTE and WORK_NOTE in turn[turn.index("--append-system-prompt") + 1]

    from . import native_commands as nc
    with tempfile.TemporaryDirectory(prefix="neyvia-guard-") as tmp:
        stuck = nc._execute_local_command({"command": "import time; time.sleep(60)", "shell": "python",
                                           "stallSeconds": 3, "timeoutMs": 40_000}, default_cwd=tmp)
        out["hung_command_stopped"] = stuck["status"] == "stalled" and stuck["stalled"] and not stuck["timedOut"] \
            and stuck["durationMs"] < 20_000 and "no output and no CPU" in stuck["error"]
        talking = nc._execute_local_command({"command": "import time\nfor i in range(5):\n    print(i, flush=True)\n    time.sleep(2)",
                                             "shell": "python", "stallSeconds": 3, "timeoutMs": 40_000}, default_cwd=tmp)
        out["working_command_kept"] = talking["status"] == "completed" and talking["stdout"].split()[-1:] == ["4"]
        repo = Path(__file__).resolve().parents[2]
        out["whole_drive_scan_refused"] = nc.wide_scan(r"grep -r foo C:\ ", repo) and nc.wide_scan("Get-ChildItem -Recurse ~", repo) \
            and nc.wide_scan("rg foo", Path.home().resolve()) and not nc.wide_scan("rg foo src", repo) \
            and not nc.wide_scan(r"dir C:\Users\user\Projects", repo) and not nc.wide_scan("ls C:/", repo) \
            and nc._execute_local_command({"command": "rg needle C:/", "shell": "cmd"}, default_cwd=tmp)["status"] == "refused"

        from . import harness_mods as hm
        surface, caps = hm.adapter("antigravity"), hm.capabilities("antigravity")
        home = Path(tmp) / "home"
        hm.install("antigravity", home=home)
        configs = [home / ".gemini/antigravity/mcp_config.json", home / ".gemini/config/mcp_config.json"]
        servers = [json.loads(path.read_text(encoding="utf-8"))["mcpServers"]["neyvia"] for path in configs]
        installed = all(row["args"][0].endswith("pack_server.py") for row in servers) \
            and "BEGIN NEYVIA PACK antigravity" in (home / ".gemini/GEMINI.md").read_text(encoding="utf-8") \
            and (home / ".gemini/skills/neyvia/SKILL.md").is_file()
        hm.remove("antigravity", home=home)
        removed = not (home / ".gemini/skills/neyvia").exists() and \
            all("neyvia" not in json.loads(path.read_text(encoding="utf-8") or "{}").get("mcpServers", {})
                for path in configs if path.exists())
        out["antigravity_real_pack"] = not surface.get("bridge") and caps.get("transport") != "command" \
            and installed and removed
    from . import harness_acp
    try:
        harness_acp.self_check()
        out["antigravity_chat_mounts_neyvia"] = "antigravity" in harness_acp.RUNTIMES
    except Exception:  # noqa: BLE001 - a failed protocol check is a failed contract
        out["antigravity_chat_mounts_neyvia"] = False

    # 11 Dec: the Claude Code pack's server (~/.claude.json) pins the live app's address, so a chat a preview Neyvia
    # started published its outputs into the live app. In a Neyvia-run turn the pack talks to the Neyvia that started it.
    import importlib.util
    import os
    spec = importlib.util.spec_from_file_location("neyvia_pack_client", Path(__file__).resolve().parents[2] / "plugins/neyvia-core/mcp/neyvia_mcp.py")
    client = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(client)
    keys = ("NEYVIA_RUN_ID", "NEYVIA_BACKEND", "NEYVIA_UI_BACKEND_URL")
    kept = {key: os.environ.get(key) for key in keys}
    try:
        os.environ.update({"NEYVIA_UI_BACKEND_URL": "http://127.0.0.1:47881", "NEYVIA_BACKEND": "http://127.0.0.1:48291"})
        os.environ.pop("NEYVIA_RUN_ID", None)
        outside = client.Backend().base
        os.environ["NEYVIA_RUN_ID"] = "run-preview"
        inside = client.Backend().base
        out["neyvia_run_turn_talks_to_its_own_neyvia"] = outside == "http://127.0.0.1:47881" and inside == "http://127.0.0.1:48291"
    finally:
        for key, value in kept.items():
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value

    # The Claude Code pack's server (~/.claude.json) in a Neyvia-run turn sends tool calls on the Claude Code mod route,
    # which knows the run's chat; outside one it keeps the outside-session route (11 Dec: outputs were filed under "mod_...").
    kept = {key: os.environ.get(key) for key in ("NEYVIA_HARNESS", "NEYVIA_RUN_ID")}
    try:
        os.environ["NEYVIA_HARNESS"] = "claude-code"
        os.environ.pop("NEYVIA_RUN_ID", None)
        spec = importlib.util.spec_from_file_location("neyvia_pack_server", Path(__file__).resolve().parents[2] / "plugins/neyvia-core/mcp/pack_server.py")
        pack = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(pack)
        sent = []
        pack.BaseBackend.request = lambda self, path, body=None, timeout=90, headers=None: sent.append(path) or {}
        pack.Backend().request("/api/ui/claude-code/mod/tool", {"tool": "neyvia.artifact.publish", "args": {}})
        os.environ["NEYVIA_RUN_ID"] = "run-preview"
        pack.Backend().request("/api/ui/claude-code/mod/tool", {"tool": "neyvia.artifact.publish", "args": {}})
        out["neyvia_run_tools_use_the_chat_route"] = sent == ["/api/ui/harness-mods/tool", "/api/ui/claude-code/mod/tool"]
    finally:
        for key, value in kept.items():
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value

    # The default model follows the newest the account offers in its tier (11 Dec: Native sat on GPT-6.1 Sol with 6.2
    # listed); a tier with no newer version offered stays (no gpt-6.2-terra on a ChatGPT account).
    from .model_catalog import newest_of_tier
    offered = ["gpt-6.2-sol", "gpt-6.2-astra", "gpt-6.1-terra", "gpt-6.1-sol", "gpt-6-luna"]
    out["default_model_follows_newest_offered"] = newest_of_tier("gpt-6.1-sol", offered) == "gpt-6.2-sol" \
        and newest_of_tier("gpt-6.1-sol", offered + ["gpt-6.3-sol"]) == "gpt-6.3-sol" \
        and newest_of_tier("gpt-6.1-terra", offered) == "gpt-6.1-terra" and newest_of_tier("gpt-6.1-sol", []) == "gpt-6.1-sol"
    # The Native options check compares routes, not the time-boxed toolbelt advice (ready / deferred / busy per call),
    # which failed every Neyvia options call on 11 Dec.
    from . import proofs_a_native_sessions as native_proofs
    source = inspect.getsource(native_proofs.check_options)
    out["native_options_ignore_advice_state"] = "'recommendationState'" in source and "newest_of_tier" in source

    # Apply never deletes the folders the running service was started from, and a restart still works when they are
    # gone (11 Dec: after in-place reloads, prune removed live's launch folders and Apply refused to restart).
    from . import neyvia_apply
    promote = (Path(__file__).resolve().parents[2] / "scripts/nx_promote.py").read_text(encoding="utf-8")
    out["prune_keeps_running_launch_folders"] = 'state["launched"]' in inspect.getsource(neyvia_apply.live) \
        and 'running.get("launched")' in inspect.getsource(neyvia_apply.prune) \
        and 'SUPERVISOR_STATE / "release.json"' in promote.split("def _restart_context", 1)[1].split("def _supervisor_ready", 1)[0]

    # Send and pay stay with Paul in Neyvia's browser in every mode (11 Dec: a Full-access chat pressed Send on a webmail
    # page and nobody was asked): both action paths call the gate, and the card is titled as an approval.
    from . import browser_owner_steps, neyvia_browser
    from .connected_sessions.neyvia import pending_request_for
    browser_source = inspect.getsource(neyvia_browser)
    out.update(browser_owner_steps.checks())
    out["browser_actions_pass_the_owner_step_gate"] = browser_source.count("gate(self.root, tab=tab, args=args, element=element, owner=owner,") == 2 \
        and browser_source.count("elements=") >= 2  # both engines pass the observed rows, so a submit sees its form's buttons
    from . import browser_site_policy as site_policy
    from .neyvia_agentview import AGENT_CLIENT
    token = AGENT_CLIENT.set({"app": "claude-code", "chatId": "366eba71-a0ea-4b77-a30e-5b9e2f5ed128"})
    try:
        out["claude_chat_questions_use_the_full_chat_id"] = site_policy.current_chat().startswith("external:claude-code:")
    finally:
        AGENT_CLIENT.reset(token)
    from .cl import browser_effects, protocol as cl_protocol
    effect_source = inspect.getsource(browser_effects.snapshot_for)
    out["verified_browser_action_is_not_reported_stale"] = "name == 'neyvia.browser.action' and not after" in effect_source \
        and "browser_snapshot(self, name, args, after=True)" in inspect.getsource(cl_protocol)
    from .connected_sessions.attention import request_attention
    held = {"questionId": "q-h", "status": "pending", "createdAt": "2026-12-11T14:55:31+00:00", "acrossTurns": True}
    ended = {"state": "completed", "startedAt": "2026-12-11T14:54:00+00:00", "updatedAt": "2026-12-11T14:56:00+00:00"}
    out["neyvia_question_outlives_the_agents_own_reply"] = request_attention(
        held, ended, None, session_status="idle", last_message_at="2026-12-11T14:55:40+00:00")["relevant"] is True \
        and request_attention(held, ended, "2026-12-11T14:57:00+00:00", session_status="idle")["relevant"] is False
    from .connected_sessions import broker as broker_module, attention as attention_module
    out["neyvia_question_answerable_after_its_run"] = 'previous.get("acrossTurns")' in inspect.getsource(broker_module.ConnectedBroker.answer) \
        and 'attention.get("acrossTurns")' in inspect.getsource(attention_module.current_run_reading)
    from .connected_sessions.neyvia import pending_request_for as _prf
    out["neyvia_stop_card_skips_agent_notes"] = _prf({"questionId": "q-n", "question": "Press?", "options": ["Approve", "Deny"],
        "status": "pending", "acrossTurns": True}).get("askedBy") == "neyvia" and 'request.askedBy === "neyvia"' in (
        Path(__file__).resolve().parents[2] / "web/src/neyvia/next/nxQuestionContext.js").read_text(encoding="utf-8")
    _mcp = (Path(__file__).resolve().parents[2] / "plugins/neyvia-core/mcp/neyvia_mcp.py").read_text(encoding="utf-8")
    out["mcp_tools_call_takes_the_instructions_names"] = "tool = self.names.get(tool) or next(" in _mcp \
        and "self.names.get(tool, tool)" in _mcp  # 11 Dec: tools_call refused atlas_scout, the name the server instructions use
    from .progressive_tools import cannot_yet
    _voice = cannot_yet(["neyvia.voice.command", "neyvia.ears.capture"]).get("voice") or []
    out["tool_search_shows_what_is_not_built_yet"] = any(row["text"].startswith("No wake word") for row in _voice) \
        and '"cannotYet", "cannotYetNote"' in _mcp
    import tempfile as _tf
    from .neyvia_perception import chat_attachment
    _att = Path(_tf.gettempdir()).resolve() / "claude" / "C--proj" / "63fbaacb-7d91-4243-b16c-2626dd73ce5c" / "images" / "1.png"
    out["perception_reads_a_chats_attached_image"] = chat_attachment(_att) and not chat_attachment(_att.with_suffix(".exe")) \
        and not chat_attachment(Path(_tf.gettempdir()).resolve() / "claude" / "x.png")
    from .tool_feelings import ASK as _felt_ask, FELT_MARK
    _model = (Path(__file__).resolve().parents[2] / "web/src/neyvia/next/nxTransparencyModel.js").read_text(encoding="utf-8")
    out["feelings_step_ends_on_a_hidden_line_not_silence"] = FELT_MARK in _felt_ask and "no further text" not in _felt_ask \
        and f'export const FELT_MARK = "{FELT_MARK}";' in _model
    out["owner_step_card_reads_as_approval"] = pending_request_for(
        {"questionId": "q-x", "question": "Press?", "title": "Claude Code needs your approval"}).get("title") == "Claude Code needs your approval"

    # The perception pane gets a typed target even when the agent passes a bare path or URL (11 Dec: an empty
    # "Nothing to read" pane after LAYA had read the chat's screenshot).
    from .cl.renderer_effects import perception_target
    out["perception_pane_types_a_bare_path"] = perception_target(r"C:\\x\\images\\1.png") == r"image:C:\\x\\images\\1.png" \
        and perception_target("https://a.test/b") == "browser:https://a.test/b" and perception_target("window:s:3") == "window:s:3"
    # A call refused before it ran drops the G lines its batch wrote, so the corrected retry's done() is not held
    # to the refused call's goal (11 Dec: kind='image' refused, kind='perception' opened, done() still said -G).
    from .cl.host import HostContext
    _pane = {"type": "object", "properties": {"kind": {"type": "string", "enum": ["perception"]}, "target": {"type": "string"}}, "required": ["kind", "target"]}
    _host = HostContext([{"name": "pane.show", "inputSchema": _pane, "annotations": {}},
                         {"name": "pane.observe", "inputSchema": {"type": "object", "properties": {}}, "annotations": {"readOnlyHint": True}}],
                        lambda name, args, action_id="": {"ok": True, "kind": "perception"})
    _refused = _host.execute("G: pane.observe().kind == 'image'\nrun pane.show(kind='image', target='x')\ndone()")
    out["refused_call_drops_its_batch_goals"] = _refused["status"] == "refused" and _host.goals == [] and "dropped 1 goal" in _refused["text"]
    # A G line's fresh observation renumbers refs; the ref written one line earlier still names the same control.
    # As observations bind them: the element as value, its token as raw.
    _el = {"id": "17", "role": "textbox", "name": "Message", "nodeKey": "d1-5"}
    _old = _host._put(dict(_el), "e", "browser", "tok-17-a", subject="h1")
    _host.subject_generations["h1"] = _host.subject_generations.get("h1", 0) + 1
    _new = _host._put(dict(_el, value="See you Sunday"), "e", "browser", "tok-17-b", subject="h1")
    _other = _host._put({"id": "9", "role": "button", "name": "Send", "nodeKey": "d1-9"}, "e", "browser", "tok-9", subject="h1")
    try:
        _same = _host.resolve(_old) == "tok-17-b"
    except Exception:
        _same = False
    _gone = {"id": "40", "role": "button", "name": "Gone", "nodeKey": "d1-40"}
    _gone_ref = _host._put(dict(_gone), "e", "browser", "tok-40", subject="h1")
    _host.subject_generations["h1"] += 1
    try:
        _host.resolve(_gone_ref)
        _still_refused = False
    except Exception:
        _still_refused = True
    # A character typed on the agent desktop arrives as itself in the app's own layout (11 Dec: "Lamb 2 kg" reached a
    # French Excel as "lqbé kg"): vk and scan come from the target thread's layout; Shift/AltGr characters go as WM_CHAR.
    _fast = (Path(__file__).with_name("cua_fast.py")).read_text(encoding="utf-8")
    out["cua_key_types_in_the_apps_own_layout"] = ("GetKeyboardLayout(u.GetWindowThreadProcessId(child" in _fast
        and "VkKeyScanExW(raw.lower() if held else raw,layout)" in _fast and "MapVirtualKeyExW(vk,0,layout)" in _fast
        and "PostMessageW(child,0x102,ord(raw),1)" in _fast and "MapVirtualKeyW(vk,0)" not in _fast)
    # A scratch Neyvia's agents keep out of the person's own folders (11 Dec: a scratch chat ran mkdir -p ~/Documents/Neyvia
    # and saved an .xlsx there). The hook refuses that command and a Write into Documents, lets the scratch's own folder
    # and ordinary commands through, and is not added outside a scratch.
    import os as _os
    from .connected_sessions.scratch_write_guard import refusal as _scratch_refusal
    from .connected_sessions.claude_stream import scratch_hooks as _scratch_hooks
    _prof, _root = r"C:\Users\someone", r"C:\work\scratch"
    _leak = "mkdir -p ~/Documents/Neyvia && python -I - <<'EOF'\np=os.path.expanduser('~/Documents/Neyvia/Sunday shopping list.xlsx')"
    _saved_root = _os.environ.pop("NEYVIA_SCRATCH_ROOT", None)
    try:
        _off = _scratch_hooks("py") == {}
        _os.environ["NEYVIA_SCRATCH_ROOT"] = _root
        _on = "scratch_write_guard.py" in json.dumps(_scratch_hooks("py"))
    finally:
        _os.environ.pop("NEYVIA_SCRATCH_ROOT", None)
        if _saved_root is not None:
            _os.environ["NEYVIA_SCRATCH_ROOT"] = _saved_root
    out["scratch_agent_keeps_out_of_the_persons_folders"] = (_off and _on
        and bool(_scratch_refusal({"tool_name": "Bash", "tool_input": {"command": _leak}}, _root, _prof))
        and bool(_scratch_refusal({"tool_name": "PowerShell", "tool_input": {"command": "Set-Content $env:USERPROFILE\\Desktop\\a.txt x"}}, _root, _prof))
        and bool(_scratch_refusal({"tool_name": "Bash", "tool_input": {"command": "cp a.xlsx /c/Users/someone/Downloads/"}}, _root, _prof))
        and bool(_scratch_refusal({"tool_name": "Write", "tool_input": {"file_path": _prof + r"\Documents\Neyvia\list.xlsx"}}, _root, _prof))
        and "C:\\work\\scratch\\files" in _scratch_refusal({"tool_name": "Write", "tool_input": {"file_path": _prof + r"\Documents\x.md"}}, _root, _prof)
        and _scratch_refusal({"tool_name": "Write", "tool_input": {"file_path": _root + r"\files\list.xlsx"}}, _root, _prof) is None
        and _scratch_refusal({"tool_name": "Write", "tool_input": {"file_path": _prof + r"\.neyvia\x.json"}}, _root, _prof) is None
        and _scratch_refusal({"tool_name": "Bash", "tool_input": {"command": "git status && ls ~/.claude"}}, _root, _prof) is None)
    # A hidden Office app whose host was stopped without its exit handler is ended by the next host (11 Dec: an orphan
    # EXCEL.EXE outlived a service restart). Only the exact process the ledger names (pid, birth, name), only when its
    # host is gone; a ledger whose process is now someone else's (another birth) is left alone.
    import subprocess as _sp, sys as _sys, tempfile as _tf, psutil as _ps
    from .cua_native_procedures import NativeApplications as _Native, LEDGERS as _LEDGERS, _write_ledger as _ledger
    _dead = _sp.Popen([_sys.executable, "-c", "pass"]); _dead.wait()
    _kept = _sp.Popen([_sys.executable, "-c", "import time; time.sleep(30)"])
    _orphan = _sp.Popen([_sys.executable, "-c", "import time; time.sleep(30)"])
    try:
        with _tf.TemporaryDirectory() as _tmp:
            _name = _ps.Process(_orphan.pid).name()
            _ledger(_tmp, {"sessionId": "a", "state": "open", "ownerPid": _dead.pid, "ownerBirth": 1.0,
                           "appProcess": {"pid": _orphan.pid, "birth": _ps.Process(_orphan.pid).create_time(), "name": _name}})
            _ledger(_tmp, {"sessionId": "b", "state": "open", "ownerPid": _dead.pid, "ownerBirth": 1.0,
                           "appProcess": {"pid": _kept.pid, "birth": 1.0, "name": _name}})
            _ledger(_tmp, {"sessionId": "c", "state": "open", "ownerPid": _os.getpid(), "ownerBirth": _ps.Process().create_time(),
                           "appProcess": {"pid": _kept.pid, "birth": _ps.Process(_kept.pid).create_time(), "name": _name}})
            _native = _Native(_tmp, register_exit=False)
            _states = {r["sessionId"]: r["state"] for r in _native.reaped}
            _ended = _orphan.wait(timeout=5) is not None
            out["native_app_orphan_ended_by_the_next_host"] = (_ended and _states == {"a": "orphan-ended", "b": "orphan-gone"}
                and _kept.poll() is None and json.loads((Path(_tmp) / _LEDGERS / "a.json").read_text(encoding="utf-8"))["state"] == "orphan-ended")
    finally:
        for _proc in (_kept, _orphan):
            if _proc.poll() is None:
                _proc.kill()
    # Office on the hidden desktop needs /x; launch_app adds it rather than refusing the agent (11 Dec, three refusals).
    from .neyvia_cua import office_own_instance as _own
    out["cua_office_launch_gets_its_own_instance"] = (_own(r"C:\Program Files\Microsoft Office\root\Office16\EXCEL.EXE", [])
        == ["/x"] and _own("WINWORD.EXE", ["/X", "a.docx"]) == ["/X", "a.docx"] and _own("notepad.exe", ["a.txt"]) == ["a.txt"])
    # A fresh Native chat with no model starts on the account's newest model of the default tier, and the route guard
    # agrees (11 Dec: the guard checked the bare floor gpt-6.1-sol, so every such chat "couldn't start" once 6.2 was offered).
    from .connected_sessions import neyvia_options as _nopts
    from .connected_sessions.neyvia import NeyviaAdapter as _Adapter
    from .connected_sessions.model import TurnOptions as _TurnOptions
    _saved_models = _nopts._codex_models
    try:
        _nopts._codex_models = lambda _root: [{"model": "gpt-6.1-sol"}, {"model": "gpt-6.2-sol"}, {"model": "gpt-6.2-luna"}]
        class _B:
            root = Path(".")
        try:
            _picked = _Adapter(_B())._route("", _TurnOptions())
        except Exception:
            _picked = None
    finally:
        _nopts._codex_models = _saved_models
    out["native_fresh_chat_starts_on_the_newest_default"] = _picked == ("neyvia-agent", "openai-codex", "gpt-6.2-sol", "default")
    # An owner step refused before the press leaves both action ledgers "refused", so after Paul's Approve the agent's
    # same actionId runs once; an ordinary failure still blocks replay (11 Dec: the approved Send was refused as
    # "may have changed state" and the agent asked Paul to press it himself).
    from .action_receipts import NativeActionStore as _Actions
    from .browser_owner_steps import _refusal
    from .runtime_diagnostics import failure_record as _failure
    from .verified_operations import VerifiedOperationStore as _Ops
    with tempfile.TemporaryDirectory(prefix="neyvia-refused-") as _tmp:
        _ops, _acts, _ran = _Ops(_tmp, "s"), _Actions(Path(_tmp), "s"), []
        _refused = _failure(_refusal("owner_step", "Pressing Send waits for Paul"), tool="neyvia.browser.action",
                            phase="execution", mutability="write")
        def _press(answer):
            def effect():
                _ran.append(answer)
                return {"ok": False, "status": "failed", "failure": _refused} if answer == "pending" else {"ok": True}
            op = _ops.execute("send-1:neyvia.browser.action", "neyvia.browser.action", authority={"granted": True},
                              request={"element": "18"}, effect=effect, verify=lambda: True)
            native = dict((op.get("result") or {}).get("effect") or {})
            if op.get("status") == "refused":
                native["status"] = "refused_before_effect"
            return native
        _first = _acts.execute("send-1", "neyvia.browser.action", {"element": "18"}, lambda: _press("pending"))
        _second = _acts.execute("send-1", "neyvia.browser.action", {"element": "18"}, lambda: _press("approved"))
        _plain = _acts.execute("other-1", "neyvia.browser.action", {"element": "9"}, lambda: {"ok": False, "status": "failed"})
        _plain_again = _acts.execute("other-1", "neyvia.browser.action", {"element": "9"}, lambda: {"ok": True})
    out["owner_refusal_reruns_after_approve"] = (_refused.get("sideEffects") == "none" and _first.get("ok") is False
        and _second.get("ok") is True and not _second.get("duplicateSuppressed") and _ran == ["pending", "approved"]
        and _plain_again.get("status") == "action_uncertain")
    from .cl.browser_effects import _supported as _browser_supported
    out["cl_browser_submit_reaches_the_owner_gate"] = (_browser_supported("neyvia.browser.action", {"action": "submit"})
                                                       and not _browser_supported("neyvia.browser.action", {"action": "drag"}))
    from .neyvia_cua import granted_launch as _granted, launch_path as _lp
    _xl = _lp("Microsoft Excel")
    out["cua_path_launch_matches_its_apps_grant"] = (_granted({"app": "Microsoft Excel"}, "Microsoft Excel")
        and (not ("\\" in _xl or "/" in _xl) or _granted({"app": "Microsoft Excel"}, _xl))
        and not _granted({"app": "Microsoft Excel"}, r"C:\Windows\System32\notepad.exe"))
    out["stale_ref_resolves_to_the_same_control"] = _same and _still_refused and _new != _old and bool(_other)

    # A pane head names a file, never the whole personal path (the path stays on hover).
    _stage = (Path(__file__).resolve().parents[2] / "web/src/neyvia/next/NxStage.jsx").read_text(encoding="utf-8")
    out["pane_head_names_the_file_not_its_path"] = "<span title={detail}>{shown}</span>" in _stage
    # art.judge takes path= and a JPG frame: the JPG is measured through a lossless PNG copy.
    from PIL import Image
    from .neyvia_art import _as_png, call as _art_call
    with tempfile.TemporaryDirectory(prefix="neyvia-art-") as tmp:
        _jpg = Path(tmp) / "frame.jpg"
        Image.new("RGB", (8, 8), (200, 90, 20)).save(_jpg)
        _png = Path(_as_png(str(_jpg)))
        _answer = _art_call(None, "art.judge", {"path": str(_jpg)})
        out["art_judge_takes_path_and_jpg"] = _png.suffix == ".png" and _png.is_file() and "Give image" not in str(_answer.get("error"))

    # Send and Pay stay Paul's on every route (11 Dec gaps 3-5).
    from .browser_owner_steps import step_of as _step_of
    _form = {"action": "http://127.0.0.1/mail/", "method": "get", "name": ""}
    _body = {"id": "7", "role": "textbox", "name": "Message", "type": "textarea", "form": _form}
    _send = {"id": "9", "role": "button", "name": "Send", "type": "submit", "form": _form}
    _search = {"id": "2", "role": "textbox", "name": "Search mail", "form": {**_form, "name": "search"}}
    _go = {"id": "3", "role": "button", "name": "Search", "type": "submit", "form": {**_form, "name": "search"}}
    out["browser_submit_gated_by_its_forms_send_button"] = _step_of("submit", _body, [_body, _send]) == "send" \
        and _step_of("submit", _search, [_search, _go, _body, _send]) is None and _step_of("fill", _body, [_body, _send]) is None
    _dom = (Path(__file__).resolve().parent / "browser_dom.js").read_text(encoding="utf-8")
    _fill = _dom[_dom.index("else if(args.action==='fill')"):_dom.index("else if(args.action==='select')")]
    out["browser_fill_never_submits"] = "requestSubmit" not in _fill and "KeyboardEvent" not in _fill and ".submit" not in _fill
    from .neyvia_cua import send_pay_step
    _window = [{"role": "Edit", "label": "Message", "focused": True}, {"role": "Button", "label": "Send"}]
    out["cua_click_on_send_or_pay_asks"] = bool(send_pay_step("click", {}, {"role": "Button", "label": "Send"})) \
        and bool(send_pay_step("click", {}, {"role": "Button", "label": "Pay £54.49"})) \
        and not send_pay_step("click", {}, {"role": "Button", "label": "Save draft"})
    out["cua_enter_into_a_send_form_asks"] = bool(send_pay_step("press_key", {"key": "Enter"}, None, _window)) \
        and bool(send_pay_step("type_text", {"text": "See you Sunday\n"}, None, _window)) \
        and not send_pay_step("press_key", {"key": "Enter"}, None, [{"role": "Edit", "label": "Search", "focused": True}]) \
        and not send_pay_step("type_text", {"text": "no newline"}, None, _window)
    _cua = (Path(__file__).resolve().parent / "neyvia_cua.py").read_text(encoding="utf-8")
    out["cua_send_pay_not_waived_in_full_access"] = 'if send_pay_step(tool, args, element, snap["data"].get("elements") or ()):\n                    external = True' in _cua.replace("\r\n", "\n")

    # L5 A take (11 Dec): the agent desktop from a Claude chat. Excel by name, the session through CL, an .xlsx pane.
    from .neyvia_cua import launch_path
    _cua_src = (Path(__file__).resolve().parent / "neyvia_cua.py").read_text(encoding="utf-8")
    out["cua_launch_by_app_name_finds_the_program"] = launch_path("C:/Apps/tool.exe") == "C:/Apps/tool.exe" \
        and 'executable = grant.get("exe") or launch_path(str(launch))' in _cua_src
    # L5 A retake (11 Dec): a session granted "Microsoft Excel" listed no windows, because Excel's process is EXCEL.
    from .neyvia_cua import CuaService as _NCU
    class _S:  # only what allowed() reads
        opened_tree = staticmethod(lambda s: set())
    _sess = {"allow": [{"app": "Microsoft Excel"}]}
    out["cua_session_granted_by_friendly_name_sees_its_windows"] = \
        _NCU.allowed(_S(), _sess, {"windowId": 1, "pid": 7, "processName": "EXCEL"}) is True \
        and _NCU.allowed(_S(), _sess, {"windowId": 2, "pid": 8, "processName": "WINWORD"}) is False
    from .cua_live_frames import _app as _frame_app  # the preview's live frame keeps the same rule
    out["cua_session_granted_by_friendly_name_sees_its_windows"] &= _frame_app("Microsoft Excel") == _frame_app("EXCEL")
    # L5a (11 Dec): an agent's "a" typed "q" in Excel on AZERTY. A pressed character is the key that types it in the
    # window's own layout: its scan code maps back to the character's own virtual key there.
    import os as _os
    if _os.name == "nt":
        from .live_app import typed_key as _typed, SCAN as _SCAN, _api as _kapi
        import ctypes as _C, ctypes.wintypes as _W
        _u = _kapi()[0]
        _lay = _u.GetKeyboardLayout(0)
        def _round(ch):
            got = _typed(0, ch)
            want = int(_u.VkKeyScanExW(ch, _lay))
            return got is not None and (int(_u.MapVirtualKeyExW(_SCAN[got[0]], 3, _lay)) & 0xFF) == (want & 0xFF) \
                and got[2] == bool((want >> 8) & 1)
        out["agent_key_press_types_the_character_in_the_apps_layout"] = all(_round(ch) for ch in "lamb2kgA,") \
            and "typed = typed_key(window_id" in (Path(__file__).resolve().parent / "live_app.py").read_text(encoding="utf-8") \
            and 'relay.send({"text": key})' in (Path(__file__).resolve().parent / "live_app.py").read_text(encoding="utf-8")
    # ...and type_text on a window with no text field (Excel's grid) types the characters instead of being refused.
    # 12 Dec: asked to read hidden Excel's cells back, an agent got nativeapp.* first and never found cua.verify.
    from .tool_intent import rank as _rank
    from .cua_native_procedures import DESCRIPTIONS as _native_descriptions
    from .neyvia_cua import DEFINITIONS as _cua_definitions
    _rows = [{"name": "neyvia." + row[0], "description": row[1], "category": "cua", "aliases": [], "available": True}
             for row in _cua_definitions]
    _rows += [{"name": "neyvia.nativeapp." + key, "description": text, "category": "nativeapp", "aliases": [],
               "available": True} for key, text in _native_descriptions.items()]
    out["search_ranks_cua_verify_first_for_reading_excel_cells"] = _rank(_rows, "read Excel cells back", 3)[0]["name"] == "neyvia.cua.verify"
    # 12 Dec: a failed check row on the finish card printed the shell wrapper and C:/Users/<name>/... .
    from .turn_loop import card_command as _card_command
    _shown = _card_command('"C:\\Windows\\System32\\WindowsPowerShell\\v1.0\\powershell.exe" -Command "python '
                           + Path.home().as_posix() + '/.neyvia/x/client.py inbox"', Path.home() / "Projects" / "x")
    out["finish_card_commands_hide_the_shell_and_home_folder"] = _shown.startswith("python ~/") and Path.home().name not in _shown
    # 12 Dec: the morning brief's FAILED rows printed a reply that was only a card's JSON, unfenced and cut off.
    from .summary_signals import card_words as _card_words
    _bare = _card_words('{"title": "Brief", "report": "brief", "ui": [{"type": "text", "text": "Your last turn was cut off.", "tone": "')
    out["bare_card_json_reads_as_its_words"] = _bare.startswith("Brief: Your last turn") and "{" not in _bare
    # 12 Dec: presence was window focus only, so a PC left with Neyvia in front never started "away" (no brief).
    _reports = (Path(__file__).resolve().parents[2] / "web" / "src" / "neyvia" / "next" / "nxReports.js").read_text(encoding="utf-8")
    from .waiting_agents import command as _waiting_command
    _reading = _waiting_command(Path.home() / ".neyvia-contract-none", {"presence": True})
    out["come_back_brief_counts_an_idle_pc_as_away"] = ("readIdle() >= IDLE_AWAY_S" in _reports and "idleSeconds >= IDLE_AWAY_S" in _reports
                                                        and set(_reading) == {"ok", "presence"})
    # 12 Dec: "aisle or recipe, and what colour?" was held whole for its taste half; the evaluator now splits it.
    from .waiting_agents import EVAL_POLICY as _eval_policy
    from .waiting_agents import owner_call as _owner_call
    out["away_evaluator_decides_the_parts_of_a_question_it_may"] = (
        "Never hold the whole question for one part of it" in _eval_policy
        and _owner_call("Should the list go by shop aisle or by recipe, and which colour should the menu card be?") == ""
        and _owner_call("Which colour should the menu card be?") == "taste")
    # 12 Dec: a turn ending "...or by recipe? • By shop aisle • By recipe" was recorded as finished, not as a question.
    from .plain_reports import asked as _asked
    out["a_question_with_its_options_written_out_still_asks"] = (
        _asked("Recipe is easier to prep.\n\nShould I group the list by shop aisle or by recipe? • By shop aisle • By recipe")
        == "Should I group the list by shop aisle or by recipe?" and _asked("The note is saved.") == "")
    # 12 Dec: a CL call read "Used a tool" and Claude's tool loading read as raw "select:mcp__neyvia__..." rows.
    _activity = (Path(__file__).resolve().parents[2] / "web" / "src" / "neyvia" / "next" / "nxThreadActivityModel.js").read_text(encoding="utf-8")
    out["cl_rows_say_what_will_be_true_after"] = "true after: ${clip(after, 64)}" in _activity and "'Loaded its tools'" in _activity
    # 12 Dec: apply42's receipt went red because the start-up self-check waited for CPU room and Paul's real questions were old.
    _repo = Path(__file__).resolve().parents[2]
    _live = (_repo / "scripts" / "live_check.py").read_text(encoding="utf-8")
    out["apply_receipt_names_old_questions_and_test_rows"] = ("\\bproof\\b" not in _live and "have waited" in _live
                                                               and "look like test data left behind" in _live)
    # 12 Dec, 33-min live run: groups that had no room, and an unfinished run, kept the receipt red.
    import importlib.util as _util
    import tempfile as _temp
    from .proof_readiness import _write as _receipt
    from .self_check import summary as _summary
    _spec = _util.spec_from_file_location("live_check_for_guard", _repo / "scripts" / "live_check.py")
    _check = _util.module_from_spec(_spec)
    _spec.loader.exec_module(_check)
    _rows = [{"group": "a", "verdict": "passed", "contracts": 2}, {"group": "b", "verdict": "not run", "why": "room", "reason": "no room", "contracts": 1}]
    with _temp.TemporaryDirectory() as _folder:
        _receipt(_folder, _summary(_rows, []))
        _verdict, _words = _check.check_self_check(None, {"health": {"selfCheck": "partial"}, "root": _folder})
    out["self_check_not_run_is_not_red"] = _verdict == "SKIP" and "1 of 2 groups passed and 1 did not run; b: no room" in _words
    # 12 Dec, L6 run 3: "Use neyvia · tools_call?" hid the question it carried, and the brief dropped the chat's own decisions.
    from .connected_sessions.claude_stream import approval_data as _approval, quiet_runner_call as _quiet
    _asked = _approval("r", "mcp__neyvia__tools_call", {"tool": "neyvia.ask_user", "arguments": {"question": "By aisle or by recipe?"}}, {}, None, None)
    _wrote = _approval("r", "mcp__neyvia__tools_call", {"tool": "neyvia.notes.write", "arguments": {}}, {}, None, None)
    _brief = (Path(__file__).resolve().parent / "morning_brief.py").read_text(encoding="utf-8")
    out["away_brief_names_the_question_and_keeps_own_decisions"] = (_asked["title"] == "Ask you: By aisle or by recipe?"
                                                                    and _wrote["title"] == "Use notes write?"
                                                                    and "Meanwhile it decided" in _brief
                                                                    and _approval("r", "mcp__neyvia__cl", {"lines": "R x = notes.search(query=\"x\")"}, {}, None, None)["title"] == "Use notes search?"
                                                                    and _quiet("mcp__neyvia__tools_call", {"tool": "neyvia.waiting.check"})
                                                                    and not _quiet("mcp__neyvia__tools_call", {"tool": "neyvia.notes.write"}))
    # 12 Dec: "New below" sat over a finished chat with nothing new below it.
    _thread = (Path(__file__).resolve().parents[2] / "web" / "src" / "neyvia" / "next" / "NxThread.jsx").read_text(encoding="utf-8")
    out["new_below_only_when_something_arrived"] = "away && fresh ?" in _thread and 'aria-label="Jump to latest"' in _thread
    out["agent_types_text_into_a_grid_window"] = 'from .live_app import type_text as live_type' in _cua.replace("\r\n", "\n") \
        and 'relay.send({"text": part})' in (Path(__file__).resolve().parent / "live_app.py").read_text(encoding="utf-8") \
        and "time.sleep(0.3)" in (Path(__file__).resolve().parent / "live_app.py").read_text(encoding="utf-8")
    # Agent-desktop sessions (12 Dec, L5a retake): one whose launched programs are gone ends (at restore and while
    # running) instead of listing "Neyvia also has open: EXCEL"; the pane names the chat that started it; Office opens
    # on a blank document at 200 % in the chat's folder, not its start screen of recent paths; an uncertain action
    # makes the agent look first instead of handing Paul the controls; and Excel cells read back as recorded proof.
    try:
        import os as _os, tempfile as _tf, psutil as _ps
        from types import SimpleNamespace as _NS
        from .neyvia_cua import CuaService as _Cua
        from .cua_sheet import blank_document as _blank, wants_blank as _wants
        _me = {"pid": _os.getpid(), "started": _ps.Process().create_time()}
        _gone = _Cua.launched_gone({"launched": [{"pid": _me["pid"], "started": _me["started"] - 50}]}) \
            and not _Cua.launched_gone({"launched": [_me]}) and not _Cua.launched_gone({})
        _tmp = Path(_tf.mkdtemp())
        _book = _blank("C:/x/EXCEL.EXE", _tmp)
        from openpyxl import load_workbook as _load
        _office = _book is not None and _load(_book).active.sheet_view.zoomScale == 200 and _blank("C:/x/EXCEL.EXE", _tmp).name == "Workbook 2.xlsx" \
            and _blank("notepad.exe", _tmp) is None and _wants(["/x"]) and not _wants(["/x", "C:/a.xlsx"])
        _stub = _NS(root=_tmp, directory=_tmp / ".neyvia/cua")
        _title = _Cua.chat_title(_stub, {"chatId": "conversation_nothing", "app": "neyvia"}) == "This chat"
        _src = _cua.replace("\r\n", "\n")
        out["agent_desktop_sessions_end_tie_open_blank_and_read_back"] = _gone and _office and _title \
            and "elif s.get(\"status\") != \"ended\" and self.launched_gone(s):" in _src \
            and 'self.pause(s, "action_outcome_unknown")' not in _src and 'refusal("inspect_first"' in _src \
            and 'blank_document(executable, self.document_folder(s))' in _src and "def verify_cells" in _src \
            and b'autoRecover="0"' in __import__("zipfile").ZipFile(_book).read("xl/workbook.xml") \
            and "self.quit_office(processes)" in _src and "if process.poll() is not None:" in _src \
            and "if recovery_listed(word):" in (Path(__file__).resolve().parent / "cua_sheet.py").read_text(encoding="utf-8") \
            and '"Started by a chat"' in (Path(__file__).resolve().parents[2] / "web/src/neyvia/next/NxPreviewPane.jsx").read_text(encoding="utf-8")
    except Exception:  # noqa: BLE001 - a contract that cannot run fails
        out["agent_desktop_sessions_end_tie_open_blank_and_read_back"] = False
    _host_src = (Path(__file__).resolve().parent / "cl" / "host.py").read_text(encoding="utf-8")
    # A G keeps its windows by id (12 Dec, L5a): done() re-checked "cua.verify(window=w3, ...)" after w3 had gone and
    # refused a task whose ten cells had all been read back; and cua.verify takes every cell of a list in one call.
    try:
        from types import SimpleNamespace as _NS2
        from .cl.host import HostContext as _HC
        _kept = _HC._goal_windows(_NS2(refs={"w3": {"raw": {"windowId": 77}}}), 'cua.verify(window=w3, expect=[])["status"]')
        _manual = (Path(__file__).resolve().parents[2] / "manuals" / "computer-use.manual.json").read_text(encoding="utf-8")
        _i = _manual.index('"neyvia.cua.verify": {')
        out["cl_goal_keeps_its_windows_and_verify_reads_a_whole_list"] = _kept == 'cua.verify(window=77, expect=[])["status"]' \
            and "selected_window = {'windowId': int(value)}" in _host_src \
            and 'if name == "neyvia.cua.capture":' in (Path(__file__).resolve().parent / "cl" / "protocol.py").read_text(encoding="utf-8") \
            and all(s in (Path(__file__).resolve().parent / "cl" / "cua_session_effects.py").read_text(encoding="utf-8")
                    for s in ("def _dispatched_session", "'dispatchedSeq'", "host.dispatch('neyvia.cua.state'")) \
            and "It opened a new blank document" in (Path(__file__).resolve().parent / "neyvia_cua.py").read_text(encoding="utf-8") \
            and "not queued.empty()" in (Path(__file__).resolve().parent / "live_app.py").read_text(encoding="utf-8") \
            and all("GRAB_LOCK" in (Path(__file__).resolve().parent / f).read_text(encoding="utf-8")
                    for f in ("cua_live_frames.py", "live_app.py", "cua_fast.py")) and '"maxItems": 64' in _manual[_i:_i + 400]
    except Exception:  # noqa: BLE001
        out["cl_goal_keeps_its_windows_and_verify_reads_a_whole_list"] = False
    out["cl_cua_action_keeps_the_agents_session"] = "latest['session'].get('id')" in _host_src \
        and "elif key == 'sessionId' and isinstance(supplied.get(key), str) and supplied[key]:" in _host_src
    import tempfile as _tmp
    from .cl.renderer_effects import _content
    with _tmp.TemporaryDirectory() as _d:
        (Path(_d) / "list.xlsx").write_bytes(b"PK\x03\x04" + bytes(range(256)) * 4)
        try:
            out["file_pane_takes_a_binary_file"] = bool(_content(_d, "file", str(Path(_d) / "list.xlsx")))
        except Exception:
            out["file_pane_takes_a_binary_file"] = False
    _cl_src = (Path(__file__).resolve().parent / "neyvia_cl.py").read_text(encoding="utf-8")
    out["failed_step_never_drops_the_call"] = "def made_by(row):" in _cl_src
    _run_view = (Path(__file__).resolve().parents[2] / "web" / "src" / "neyvia" / "next" / "nxRunViewModel.js")
    out["viewer_caption_names_the_folder_not_its_path"] = (not _run_view.is_file()) or \
        "Found in ${folderName(asset.folder)" in _run_view.read_text(encoding="utf-8")

    # A publish from a Neyvia-started chat with no sessionId lands on that chat's Outputs card (the full chat id).
    from .chat_work import CALLER_CHAT
    from .connected_sessions.claude_items import session_identity
    from .neyvia_outputs import listing, publish
    from .neyvia_workspace_tools import workspace_for
    with tempfile.TemporaryDirectory(prefix="neyvia-outputs-") as tmp:
        root = Path(tmp)
        (root / "door.png").write_bytes(bytes.fromhex("89504e470d0a1a0a0000000d49484452000000010000000108060000001f15c4890000000d49444154789c6360000002000154a24f5d0000000049454e44ae426082"))
        service, chat = workspace_for(root), "5a3bde2f-23c8-4f5a-ab14-a06bf2327b05"
        token = CALLER_CHAT.set(chat)
        try:
            published = publish(service, {"path": str(root / "door.png"), "title": "Door material"})
        finally:
            CALLER_CHAT.reset(token)
        mine = listing(service, {"sessionId": session_identity(chat), "limit": 5, "offset": 0}).get("artifacts", [])
        out["chat_publish_lands_on_its_outputs"] = published.get("ok") is not False and [row.get("title") for row in mine] == ["Door material"]

    # Home composer (11 Dec): the first Enter after typing did nothing, because start() returned silently while the
    # destination for the new words was still being checked (250 ms debounce plus a round trip). That Enter now waits
    # for this draft's destination, asks for it at once, and starts the chat when it lands.
    _new_chat = (Path(__file__).resolve().parents[2] / "web" / "src" / "neyvia" / "next" / "NxNewChat.jsx")
    _nc = _new_chat.read_text(encoding="utf-8").replace("\r\n", "\n") if _new_chat.is_file() else ""
    out["home_first_enter_starts_the_chat"] = (not _new_chat.is_file()) or (
        "|| noProjectReason || !destinationReady) return;" not in _nc
        and "setSendWaiting(routeKey); return; }" in _nc
        and "}, waitingNow ? 0 : 250);" in _nc
        and "if (!destination.error) void startRef.current?.();" in _nc
        and 'event.key === "Enter" && !event.shiftKey && !event.isComposing' in _nc)

    # Every final answer ended with "The authorized turn ended; the best version is kept." (11 Dec): the version loop's
    # stop reason was appended to the delivered answer. It stays in the receipt (stopReason), never in the answer.
    from .version_loop import delivery_text
    _vl = (Path(__file__).resolve().parent / "version_loop.py").read_text(encoding="utf-8")
    _tl = (Path(__file__).resolve().parent / "turn_loop.py").read_text(encoding="utf-8")
    _said = delivery_text({"deliveryAnswer": "Fixed the header.", "stopReason": "Turn ended; kept the best version.",
                           "reportCards": []})
    out["final_answer_has_no_harness_stop_line"] = _said == "Fixed the header." \
        and "authorized turn ended" not in _vl and 'receipt["stopReason"]' not in _tl \
        and 'stopReason=delivery["why"]' in _vl

    # A finished one-shot task showed "Pause … Keep going" under Done (11 Dec): every delivery carried the pause card
    # raised at its last version. At delivery the loop has ended, so a pause card shows only while the delivered
    # version still has a broken finding; a clean task delivers no next-round card.
    import os as _os2
    import uuid as _uuid
    from .version_loop import VersionLoop, task_round
    _saved_root = _os2.environ.get("NEYVIA_UI_STATE_ROOT")
    with tempfile.TemporaryDirectory(prefix="neyvia-pause-gate-") as _state:
        _os2.environ["NEYVIA_UI_STATE_ROOT"] = _state
        try:
            _clean = VersionLoop("contract-oneshot-" + _uuid.uuid4().hex, brief={"done": [], "keep": []}, rounds=2)
            _clean.record({"answer": "Done."}, findings=[])
            _raised = any('"report": "pause"' in card for card in _clean.cards)
            _clean_cards = _clean.deliver("Turn ended; kept the best version.")["cards"]
            _open = VersionLoop("contract-open-" + _uuid.uuid4().hex, brief={"done": [], "keep": []}, rounds=2)
            _open.record({"answer": "Half."}, findings=[{"check": "build", "kind": "broken", "value": "failed"}])
            _open.record({"answer": "Still half."}, findings=[{"check": "build", "kind": "broken", "value": "failed"}])
            _open_cards = _open.deliver("Turn ended; kept the best version.")["cards"]
            _task = task_round({"id": _uuid.uuid4().hex, "session": ""}, "completed", "Renamed the file.")
            out["done_task_raises_no_next_round_card"] = _raised \
                and not any('"report": "pause"' in card for card in _clean_cards) \
                and sum('"report": "pause"' in card for card in _open_cards) == 1 \
                and not any('"report": "pause"' in card for card in _task["cards"])
        finally:
            if _saved_root is None:
                _os2.environ.pop("NEYVIA_UI_STATE_ROOT", None)
            else:
                _os2.environ["NEYVIA_UI_STATE_ROOT"] = _saved_root
    # The judge reads only its own chat's recorded action steps (11 Dec: a chat writing to Gran was judged on "Pay
    # £54.49", a Larder checkout click from another chat that browser.state listed with every open tab).
    out["judge_reads_only_its_chats_steps"] = _judge_reads_only_own_steps()
    return out


def cli_update_guard(*, evidence=None) -> dict[str, bool]:
    """Keep the fixture's npm environment and admission overrides out of the service process."""
    import os
    from .subprocess_utils import capture_bounded_process
    env = dict(os.environ, PYTHONPATH=str(Path(__file__).resolve().parents[1]))
    with tempfile.TemporaryDirectory(prefix="neyvia-cli-contract-") as cwd:
        run = capture_bounded_process([sys.executable, "-c", "import json; from grant_agent.chat_guard_contracts "
                                       "import _cli_update_fixture; e = {}; checks = _cli_update_fixture(e); "
                                       "print(json.dumps({'checks': checks, 'evidence': e}))"],
                                      cwd=cwd, env=env, input_text=None, timeout=180)
    if run["returncode"] or run["timedOut"]:
        raise AssertionError(run["stderr"] or "CLI update contract timed out")
    output = json.loads(run["stdout"].splitlines()[-1])
    if evidence is not None:
        evidence.update(output["evidence"])
    return output["checks"]


def _cli_update_fixture(evidence) -> dict[str, bool]:
    """Exercise both update entry points with real npm, an offline tarball and a disposable prefix."""
    import io
    import os
    import platform
    import shlex
    import subprocess
    import tarfile
    from contextlib import ExitStack
    from types import SimpleNamespace
    from unittest.mock import patch
    from . import runtime_auto_update as updater
    from .models import RuntimeInstallStatus

    evidence["periodicUpdates"] = _periodic_update_fixture()
    package, version = "@openai/codex", "0.177.3"
    standard = f"npm install -g {package}@latest"
    error = "Error: Missing optional dependency @openai/codex-win32-x64"
    with tempfile.TemporaryDirectory(prefix="neyvia-cli-update-") as tmp, ExitStack() as stack:
        root = Path(tmp)
        prefix = root / "npm prefix"
        archive = root / "scratch-codex.tgz"
        binary = updater._npm_bin(package, prefix)
        arm = platform.machine().lower() in {"arm64", "aarch64"}
        platform_package = "node_modules/@openai/codex-" + sys.platform + ("-arm64" if arm else "-x64")
        suffix = {"win32": "pc-windows-msvc", "linux": "unknown-linux-musl", "darwin": "apple-darwin"}[sys.platform]
        vendor = platform_package + "/vendor/" + ("aarch64-" if arm else "x86_64-") + suffix + "/bin/"
        ext = ".exe" if os.name == "nt" else ""
        entry = ("#!/usr/bin/env node\nconst fs = require('fs');\n"
                 "fs.appendFileSync(process.env.PROBE_LOG, 'version\\n');\n"
                 "if (fs.existsSync(process.env.PROBE_FAULT)) {console.error(" + json.dumps(error)
                 + "); console.error('Node.js v24'); process.exit(1)}\nconsole.log('codex-cli 0.177.3');\n")
        # The two native files are witnesses for the Windows package layout. Node runs the fixture CLI.
        with tarfile.open(archive, "w:gz") as tar:
            files = {"package.json": json.dumps({"name": package, "version": version, "bin": {"codex": "bin/codex.js"}}),
                     "bin/codex.js": entry, platform_package + "/package.json": '{"version":"0.177.3"}',
                     vendor + "codex" + ext: "codex", vendor + "codex-code-mode-host" + ext: "host"}
            for name, value in files.items():
                member = tarfile.TarInfo("package/" + name)
                data = value.encode()
                member.size, member.mode = len(data), 0o755
                tar.addfile(member, io.BytesIO(data))
        log, fault = root / "probes", root / "fail-start"
        env = {"NPM_CONFIG_PREFIX": str(prefix), "NPM_CONFIG_CACHE": str(root / "cache"),
               "NPM_CONFIG_USERCONFIG": str(root / "npmrc"), "NPM_CONFIG_GLOBALCONFIG": str(root / "globalrc"),
               "NPM_CONFIG_OFFLINE": "true", "NPM_CONFIG_AUDIT": "false", "NPM_CONFIG_UPDATE_NOTIFIER": "false",
               "PROBE_LOG": str(log), "PROBE_FAULT": str(fault), "NEYVIA_UI_STATE_ROOT": str(root)}
        stack.enter_context(patch.dict(os.environ, env))
        from .ui_command_bus import state_root
        assert state_root(root) == root.resolve()
        evidence["uiDatabase"] = str(root / ".agent_control/ui_commands.sqlite3")
        original = subprocess.run
        bounded = updater.capture_bounded_process
        quoted = subprocess.list2cmdline([str(archive)]) if os.name == "nt" else shlex.quote(str(archive))
        installs = []
        recover_on_retry = False

        def offline_install(command, **kwargs):
            # Only the registry operand changes. npm installs the archive, generates the shim and exits itself.
            if isinstance(command, str):
                assert command.startswith("npm install -g ") and command.endswith(package + "@latest"), command
                assert kwargs["env"]["NPM_CONFIG_PREFIX"] == str(prefix)
                installs.append(command)
                if recover_on_retry and "--include=optional" in command:
                    fault.unlink(missing_ok=True)
                command = command.replace(package + "@latest", quoted)
            return bounded(command, **kwargs)

        stack.enter_context(patch.object(updater, "capture_bounded_process", offline_install))
        stack.enter_context(patch.object(updater, "user_npm_prefix", return_value=prefix))
        stack.enter_context(patch.object(updater, "latest_npm_release", return_value={"version": version}))
        stack.enter_context(patch.object(updater, "tool_update_admission", return_value={"allowed": True}))
        stack.enter_context(patch.object(updater, "runtime_subprocess_env", return_value=dict(os.environ)))
        # Seed the already-current manifest. Every subsequent install is driven by the production updater.
        seed = original(f"npm install -g {quoted}", shell=True, cwd=root, env=dict(os.environ), capture_output=True,
                        timeout=30, **updater.hidden_windows_subprocess_kwargs())
        assert seed.returncode == 0, seed.stderr
        folder = updater.npm_package_dir(package, prefix)
        host = folder / vendor / ("codex-code-mode-host" + ext)

        def user_round(release=lambda _: True):
            return updater.update_user_global_clis(root, packages={package: "codex"}, in_use=lambda *_: False,
                                                  release=release, timeout_seconds=30)

        assert user_round()["clis"][0]["reason"] == "already_current"
        launches = log.read_bytes()
        assert launches and user_round()["clis"][0]["reason"] == "already_current" and log.read_bytes() == launches
        host.unlink()
        assert user_round(lambda _: False)["status"] == "deferred" and not installs
        repaired = user_round()
        assert repaired["updatedCount"] == 1 and host.is_file(), repaired
        fault.touch()
        binary.touch()  # new install mtime invalidates the successful probe
        failed = user_round()
        row = failed["clis"][0]
        assert failed["status"] == row["status"] == "failed" and row["attempts"] == 2 and failed["updatedCount"] == 0
        assert error in row["reason"] and row["repairCommand"] in failed["message"] and str(prefix) in row["repairCommand"]
        recover_on_retry = True
        repaired = user_round()
        assert repaired["updatedCount"] == 1 and repaired["clis"][0]["attempts"] == 2, repaired
        status = RuntimeInstallStatus("codex", "Codex", True, command=str(binary), version=version)
        stack.enter_context(patch.object(updater, "runtime_adapter_map", return_value={
            "codex": SimpleNamespace(update=lambda _: {"command": standard}, doctor=lambda _: status)}))
        stack.enter_context(patch.object(updater, "detect_runtime_statuses", return_value=[status]))
        def managed_round():
            return updater.ensure_runtime_auto_update(root, runtime_ids=["codex"], in_use=lambda *_: False,
                                                      release=lambda _: True, timeout_seconds=30)
        assert managed_round()["status"] == "passed"
        launches = log.read_bytes()
        assert managed_round()["cacheHit"] and log.read_bytes() == launches
        fault.touch()
        binary.touch()
        recover_on_retry = False
        failed = managed_round()
        assert failed["status"] == "failed" and error in failed["message"] and failed["runtimes"][0]["attempts"] == 2
        recover_on_retry = True
        repaired = managed_round()
        assert repaired["status"] == "passed" and repaired["runtimes"][0]["attempts"] == 2
        evidence.update(_connections_update_fixture(root, archive, host.relative_to(folder), version, log))
        return {"already_current_proved_and_cached": True, "broken_cli_retried_once": True,
                "managed_receipt_rechecks_changed_install": True, "failed_update_names_repair": True,
                "missing_codex_host_repaired_after_idle_release": True, "staged_update_preserves_launcher": True,
                "automatic_claude_updates_verified": True, "package_change_refreshes_models": True}


def _periodic_update_fixture():
    """Run the scheduled worker against a disposable, offline Claude npm package and a local native stand-in."""
    import io
    import os
    import shlex
    import subprocess
    import tarfile
    from contextlib import ExitStack
    from types import SimpleNamespace
    from unittest.mock import patch
    from . import claude_updates, connections_install, runtime_auto_update as updater
    from .connected_sessions import broker
    from .ui_command_bus import bus_for

    package = claude_updates.PACKAGE
    with tempfile.TemporaryDirectory(prefix="neyvia-scheduled-") as tmp, ExitStack() as stack:
        root = Path(tmp).resolve()
        prefix, managed = root / "npm prefix", root / "managed"
        config = root / ".claude"
        config.mkdir()
        settings = config / "settings.json"
        env = dict(os.environ, HOME=tmp, USERPROFILE=tmp, CLAUDE_CONFIG_DIR=str(config), NEYVIA_UI_STATE_ROOT=tmp,
                   NEYVIA_MANAGED_RUNTIME_ROOT=str(managed), NPM_CONFIG_PREFIX=str(prefix), NPM_CONFIG_OFFLINE="true",
                   NPM_CONFIG_CACHE=str(root / "cache"), NPM_CONFIG_USERCONFIG=str(root / "npmrc"),
                   NPM_CONFIG_GLOBALCONFIG=str(root / "globalrc"), NPM_CONFIG_AUDIT="false",
                   NPM_CONFIG_UPDATE_NOTIFIER="false", NEYVIA_TOOL_AUTO_UPDATE="1")
        for key in ("FLUXIO_RUNTIME_ROOT", "SYNTELOS_RUNTIME_ROOT", "SYNTHELOS_RUNTIME_ROOT",
                    "DISABLE_UPDATES", "DISABLE_AUTOUPDATER", "CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC"):
            env.pop(key, None)
        stack.enter_context(patch.dict(os.environ, env, clear=True))
        assert not updater.tool_update_admission(root)["allowed"]
        stack.enter_context(patch.object(updater, "tool_update_admission", return_value={"allowed": True}))
        stack.enter_context(patch.object(connections_install, "_external_python_tools", return_value={}))
        stack.enter_context(patch.object(updater, "runtime_adapter_map", return_value={}))
        stack.enter_context(patch.object(updater, "ensure_runtime_auto_update", return_value={"runtimes": []}))
        stack.enter_context(patch.object(claude_updates, "_native_launcher", return_value=None))
        stack.enter_context(patch.object(updater, "executable_in_use", return_value=False))

        modules = prefix / ("node_modules" if os.name == "nt" else "lib/node_modules")
        for name in (package, "unrelated"):
            folder = modules / name
            folder.mkdir(parents=True)
            (folder / "package.json").write_text(json.dumps({"name": name, "version": "1.0.0"}), encoding="utf-8")
        archive = root / "local-claude.tgz"
        with tarfile.open(archive, "w:gz") as tar:
            for name, value in {
                "package.json": json.dumps({"name": package, "version": "1.1.0", "bin": {"claude": "cli.js"}}),
                "cli.js": "#!/usr/bin/env node\nconsole.log('1.1.0 (Claude Code)');\n",
            }.items():
                member = tarfile.TarInfo("package/" + name)
                data = value.encode()
                member.size, member.mode = len(data), 0o755
                tar.addfile(member, io.BytesIO(data))

        events, installs, expired = [], [], []
        idle = False
        adapter = SimpleNamespace(expire_models=lambda: expired.append(True))
        owner = SimpleNamespace(release_for_update=lambda app: idle, registry=SimpleNamespace(loaded=lambda app: adapter),
                                events=SimpleNamespace(publish=events.append))
        stack.enter_context(patch.object(broker, "loaded_broker", return_value=owner))
        latest = stack.enter_context(patch.object(updater, "latest_npm_release", return_value={"version": "1.1.0"}))
        capture = updater.capture_bounded_process

        def offline(command, **kwargs):
            if isinstance(command, str):
                assert command == f"npm install -g --allow-scripts={package} {package}@stable" and kwargs["env"]["NPM_CONFIG_PREFIX"] == str(prefix)
                installs.append(command)
                quoted = subprocess.list2cmdline([str(archive)]) if os.name == "nt" else shlex.quote(str(archive))
                command = command.replace(package + "@stable", quoted)
            return capture(command, **kwargs)

        stack.enter_context(patch.object(updater, "capture_bounded_process", offline))
        settings.write_text('{"env":{"DISABLE_AUTOUPDATER":"1"}}', encoding="utf-8")
        paused = updater.update_user_global_clis(root, record=False)
        assert paused["clis"][0]["reason"] == "claude_updates_disabled" and not latest.called
        settings.write_text('{"autoUpdatesChannel":"stable"}', encoding="utf-8")
        deferred = updater.update_tools_when_due(root)
        assert deferred["status"] == "deferred" and deferred["retryAfter"] == 300 and not installs and not events
        latest.assert_called_once_with(package, channel="stable")
        assert updater.update_tools_when_due(root)["reason"] == "recent_check"
        idle = True
        timer = managed / "connections/automatic-updates.json"
        timer.unlink()
        updated = updater.update_tools_when_due(root)
        assert updated["status"] == "passed" and updated["updatedCount"] == 1, updated
        assert len(installs) == 1 and updater._installed_npm_version(package, prefix) == "1.1.0"
        assert updater._installed_npm_version("unrelated", prefix) == "1.0.0"
        assert expired and len(events) == 1 and events[0]["type"] == "provider.models.changed"
        assert bus_for(root).get("tool.update.last")["updatedCount"] == 1
        assert updater.update_tools_when_due(root)["reason"] == "recent_check"
        latest.return_value = {"version": ""}
        for delay in (300, 600):
            previous = json.loads(timer.read_text(encoding="utf-8"))
            timer.write_text(json.dumps({**previous, "nextCheck": 0}), encoding="utf-8")
            offline_round = updater.update_tools_when_due(root)
            assert offline_round["status"] == "deferred" and offline_round["retryAfter"] == delay
        assert len(installs) == len(events) == 1

        # A repeated success message alone must never count as a second upgrade.
        native = root / ("native.cmd" if os.name == "nt" else "native")
        version_file = root / "version"
        version_file.write_text("1.0.0\n", encoding="ascii")
        native.write_text(('@echo off\nif "%1"=="--version" (type version) else (>version echo 1.1.0 & echo Updated to version 1.1.0)\n'
                           if os.name == "nt" else '#!/bin/sh\nif [ "$1" = --version ]; then cat version; else echo 1.1.0 > version; echo Updated to version 1.1.0; fi\n'),
                          encoding="ascii")
        native.chmod(0o755)
        with patch.object(claude_updates, "_native_launcher", return_value=native):
            first = claude_updates.update_native(root)
            assert first["status"] == "updated" and first["after"] == "1.1.0", first
            assert claude_updates.update_native(root)["status"] == "failed"
        return {"npm": "1.0.0 -> 1.1.0", "native": first["after"], "channel": "stable",
                "busyRetrySeconds": deferred["retryAfter"], "offlineRetrySeconds": [300, 600],
                "modelEvents": len(events), "unrelatedPreserved": True}


def _connections_update_fixture(root, archive, host_relative, version, log):
    import base64
    import hashlib
    import os
    import shutil
    import subprocess
    from contextlib import ExitStack
    from unittest.mock import patch
    from . import cli_installer as installer, connections_install as connections, runtime_updates
    managed = root / "connections runtime"
    package = "@openai/codex"
    npm = shutil.which("npm.cmd" if os.name == "nt" else "npm")
    integrity = base64.b64encode(hashlib.sha512(archive.read_bytes()).digest()).decode()
    release = {"version": version, "integrity": "sha512-" + integrity, "registry": "offline-fixture"}
    damage = False
    rejected = []

    def transport(argv, **kwargs):
        if isinstance(argv, list) and "pack" in argv:
            dest = Path(argv[argv.index("--pack-destination") + 1])
            shutil.copyfile(archive, dest / archive.name)
            return subprocess.CompletedProcess(argv, 0, json.dumps([{"filename": archive.name}]), "")
        result = subprocess.run(argv, **kwargs)
        if damage and isinstance(argv, list) and "install" in argv and result.returncode == 0:
            stage = Path(argv[argv.index("--prefix") + 1])
            (stage / "node_modules" / package / host_relative).unlink()
        return result

    perform = installer.perform_cli_action
    def action(workspace, ident, operation, **kwargs):
        receipt = perform(workspace, ident, operation, approved=kwargs["approved"], approval_id=kwargs["approval_id"],
                          runtime_root=managed, resolver=lambda *a, **k: release, runner=transport, npm_path=npm)
        if damage:
            rejected.append({"status": receipt["status"], "detail": receipt.get("detail")})
        return receipt

    with ExitStack() as stack:
        for module in (installer, connections):
            stack.enter_context(patch.object(module, "neyvia_managed_runtime_root", return_value=managed))
        stack.enter_context(patch.object(installer, "perform_cli_action", action))
        stack.enter_context(patch.object(runtime_updates, "latest_npm_release", return_value=release))
        stack.enter_context(patch.object(connections, "environment", return_value=dict(os.environ)))
        stack.enter_context(patch.object(connections, "_external_python_tools", return_value={}))
        stack.enter_context(patch.object(connections, "_update_in_use", return_value=False))
        stack.enter_context(patch.object(connections, "prerequisite", return_value=npm))
        seeded = action(root, "codex", "install", approved=True, approval_id="fixture-consent")
        assert seeded["ok"], seeded
        launcher = Path(seeded["launcherPath"])
        stack.enter_context(patch.object(connections, "command", return_value=str(launcher)))
        manifest = installer.load_manifest("codex")
        manifest_path = installer._manifest_path(managed, "codex")
        def hashes():
            return {path.relative_to(managed).as_posix(): hashlib.sha256(path.read_bytes()).hexdigest()
                    for path in (launcher, manifest_path)}
        before = hashes()
        assert connections.update_installed(root)["status"] == "passed"
        count = log.read_bytes()
        assert connections.update_installed(root)["status"] == "passed" and log.read_bytes() == count
        (Path(manifest["installDir"]) / "node_modules" / package / host_relative).unlink()
        damage = True
        failed = connections.update_installed(root)
        row = next(item for item in failed["clis"] if item["package"] == package)
        assert failed["status"] == "failed" and row["attempts"] == 2 and host_relative.name in row["reason"], row
        after_rejections = hashes()
        assert before == after_rejections and installer.load_manifest("codex") == manifest
        assert len(rejected) == 2 and all(r["status"] == "failed" and host_relative.name in r["detail"] for r in rejected)
        damage = False
        repaired = connections.update_installed(root)
        after = installer.load_manifest("codex")
        assert repaired["updatedCount"] == 1 and after["installDir"] != manifest["installDir"], repaired
        assert (Path(after["installDir"]) / "node_modules" / package / host_relative).is_file()
        return {"rejectedCandidates": rejected, "beforeSha256": before, "afterRejectionsSha256": after_rejections,
                "repairedUpdates": repaired["updatedCount"]}


def _judge_reads_only_own_steps() -> bool:
    """Real recorders (laya_drive.Driver) write steps for two chats; the real trajectory reader builds each chat's
    evidence from a tool result that shows both chats' steps plus a legacy step with no chat. Each chat keeps only its
    own; the legacy step counts for neither."""
    import time
    from types import SimpleNamespace
    from .laya_drive import Driver, drive_summary
    from .trajectory_judge.trajectory import build
    gran, larder = "01900000-0000-7000-8000-000000000003", "external:claude-code:pc:01900000-0000-7000-8000-000000000004"
    with tempfile.TemporaryDirectory(prefix="neyvia-judge-scope-") as tmp:
        excel = Driver(tmp, "computer", "Fill the lunch sheet", chat=gran)      # Gran's own desktop task
        excel.learn_by_watching({"cell": "B2"}, {"verb": "type_text", "target": {"name": "Cell B2"}, "args": {"text": "6"}},
                                verified=True, evidence={})
        shop = Driver(tmp, "browser", "Check out the basket")                    # acts in Larder's chat
        shop.learn_by_watching({"page": "/checkout"}, {"action": "click", "target": {"role": "button", "name": "Pay £54.49"}},
                               verified=True, evidence={}, chat=larder)
        legacy = shop.learn_by_watching({"page": "/basket"}, {"action": "click", "target": {"name": "Legacy basket step"}},
                                        verified=True, evidence={})["row"]
        legacy.pop("chatId", None)                                               # written before steps named a chat
        shared = {"tabs": [{"url": "http://larder.localhost/checkout", "drive": drive_summary(shop.rows, shop.task_id)}],
                  "sessions": [{"owner": {"chatId": gran}, "layaDrive": excel.summary()}]}
        outputs = {"plain": "Script completed\nOutput:\n" + json.dumps(shared, ensure_ascii=False),
                   "nested": json.dumps(["M stamp", json.dumps({"result": shared}, ensure_ascii=False)], ensure_ascii=False)}

        def transcript(session):
            items = [{"id": "u1", "seq": 0, "kind": "user", "data": {"text": "Tell Gran we'll bring dessert"}}]
            items += [{"id": "t" + str(index), "seq": 4 * (index + 1), "kind": "tool",
                       "data": {"name": "exec", "status": "completed", "output": output}}
                      for index, output in enumerate(outputs.values())]
            return {"items": items, "has_earlier": False}
        adapter = SimpleNamespace(read=lambda session, **_: transcript(session))
        broker = SimpleNamespace(root=tmp, _adapter=lambda app: adapter, store=SimpleNamespace(session_runs=lambda session: []))

        def evidence(session):
            steps = build(broker, {"sessionId": session, "workspaceRoot": tmp}, time.monotonic() + 60)["steps"]
            tools = [step for step in steps if step["kind"] == "tool"]
            return json.dumps(tools, ensure_ascii=False), [step["data"].get("otherChatStepsOmitted") for step in tools]
        mine, mine_left = evidence("external:codex:pc:" + gran)
        theirs, theirs_left = evidence(larder)
    return (len(excel.rows) == 1 and excel.rows[0].get("chatId") == gran and shop.rows[0].get("chatId") == larder
            and "Cell B2" in mine and "Pay" not in mine and "Legacy basket" not in mine and mine_left == [2, 2]
            and "Pay" in theirs and "Cell B2" not in theirs and "Legacy basket" not in theirs and theirs_left == [2, 2])


def self_check() -> dict:
    contracts = checks()
    return {"passed": all(contracts.values()), "count": len(contracts), "contracts": contracts, "modelCalls": 0}


if __name__ == "__main__":
    print(json.dumps(self_check(), indent=1))
