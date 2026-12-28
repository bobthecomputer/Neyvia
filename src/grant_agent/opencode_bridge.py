from __future__ import annotations

import argparse
import hashlib
import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Any

try:
    from . import tool_discovery
    from .connected_sessions.codex_host import lines_or_stop
    from .subprocess_utils import hidden_windows_subprocess_kwargs, own_python_path
except ImportError:  # pragma: no cover - direct script fallback
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    from grant_agent import tool_discovery
    from grant_agent.connected_sessions.codex_host import lines_or_stop
    from grant_agent.subprocess_utils import hidden_windows_subprocess_kwargs, own_python_path

STRUCTURED_EVENT_PREFIX = "FLUXIO_EVENT:"
NEYVIA_SERVER = "neyvia_main_chat"  # Neyvia's tools in the main chat's own run


def emit_event(
    *,
    kind: str,
    message: str,
    status: str = "running",
    data: dict[str, Any] | None = None,
) -> None:
    payload = {
        "kind": kind,
        "message": message,
        "status": status,
        "data": data or {},
    }
    print(f"{STRUCTURED_EVENT_PREFIX}{json.dumps(payload, ensure_ascii=True)}", flush=True)


def _event_text(payload: dict[str, Any]) -> str:
    part = payload.get("part")
    if isinstance(part, dict) and str(part.get("type") or "").lower() == "text":
        return str(part.get("text") or "").strip()
    if str(payload.get("type") or "").lower() == "text":
        value = payload.get("text")
        if isinstance(value, str):
            return value.strip()
    return ""


def _event_session_id(payload: dict[str, Any]) -> str:
    value = payload.get("sessionID") or payload.get("sessionId")
    if value:
        return str(value)
    part = payload.get("part")
    if isinstance(part, dict):
        value = part.get("sessionID") or part.get("sessionId")
        if value:
            return str(value)
    return ""


def _compact(value: object, *, limit: int = 500) -> str:
    text = " ".join(str(value or "").split())
    if len(text) <= limit:
        return text
    return text[: max(0, limit - 1)].rstrip() + "..."


def _launch(
    *,
    opencode_command: str,
    model: str,
    title: str,
    variant: str,
    operation_mode: str,
    external_directories: list[str] | None,
    max_steps: int | None,
    instructions_file: str,
    neyvia_server: dict[str, Any] | None = None,
    project_root: str = "",
) -> tuple[list[str], dict[str, str]]:
    # OpenCode takes its project folder from PWD before the process working directory, so a bridge started from a shell
    # in another folder would work (and refuse files as "external") there. Name the folder explicitly, both ways.
    workdir = os.getcwd()
    args = [opencode_command, "run", "--format", "json", "--dir", workdir]
    if model:
        args.extend(["--model", model])
    if title:
        args.extend(["--title", title])
    if variant:
        args.extend(["--variant", variant])
    from .saved_keys import for_program
    from .project_programs import opencode as project_start
    child_env = for_program(os.environ, "opencode", "", model)
    config = json.loads(child_env.get("OPENCODE_CONFIG_CONTENT") or "{}")
    if not isinstance(config, dict):
        raise ValueError("OpenCode inline configuration must be an object")
    if neyvia_server:
        # Under a name of its own, so that no other server of the person's is let into a read-only chat with it.
        config["mcp"] = {**(config.get("mcp") or {}), NEYVIA_SERVER: {
            "type": "local", "command": [neyvia_server["command"], *neyvia_server["args"]], "environment": neyvia_server["env"],
            "enabled": True, "timeout": 120000}}
        child_env = {**child_env, "OPENCODE_CONFIG_CONTENT": json.dumps(config, separators=(",", ":"))}
    if operation_mode == "chat":
        config["permission"] = {
                    "*": "deny",
                    "read": "allow",
                    "glob": "allow",
                    "grep": "allow",
                    "lsp": "allow",
                    "webfetch": "allow",
                    "websearch": "allow",
                    "edit": "deny",
                    "bash": "deny",
                    "task": "deny",
                    "skill": "deny",
                    "external_directory": "deny",
                    **({NEYVIA_SERVER + "_*": "allow"} if neyvia_server else {}),  # Neyvia's own checks decide each call
                }
        child_env = {**child_env, "OPENCODE_CONFIG_CONTENT": json.dumps(config, separators=(",", ":"))}
    # After the permissions above: what the project says about permissions is weighed against them.
    child_env = project_start(None, workdir, child_env, _popen_args([opencode_command]), project=project_root)
    own_agent = ""
    if operation_mode == "chat":
        from .project_programs import opencode_holds
        child_env, own_agent, _ = opencode_holds(child_env, workdir, "read-only", base="build")
    child_env["PWD"] = workdir
    config = json.loads(child_env.get("OPENCODE_CONFIG_CONTENT") or "{}")
    if operation_mode == "mission" and external_directories:
        permission = config.setdefault("permission", {})
        if not isinstance(permission, dict):
            raise ValueError("Cannot merge scoped directories into a shorthand permission policy")
        directories = permission.get("external_directory", {})
        if isinstance(directories, str):
            directories = {"*": directories}
        if not isinstance(directories, dict):
            raise ValueError("OpenCode external_directory policy must be a mapping or permission action")
        directories = dict(directories)
        for directory in external_directories:
            approved = Path(directory).expanduser()
            if not approved.is_absolute() or approved == Path(approved.anchor):
                raise ValueError("External directory grants require a specific absolute directory")
            for value in {str(approved), approved.as_posix()}:
                directories[value.rstrip("/\\") + "/*"] = "allow"
                directories[value.rstrip("/\\") + "\\*"] = "allow"
        permission["external_directory"] = directories
    if max_steps is not None or instructions_file:
        if max_steps is not None and (isinstance(max_steps, bool) or not isinstance(max_steps, int) or max_steps < 1):
            raise ValueError("OpenCode max_steps must be a positive integer")
        # Own the selected agent's budget rather than mutating the user's build
        # agent or trusting a provider default that may have no step limit.
        agents = config.setdefault("agent", {})
        if not isinstance(agents, dict):
            raise ValueError("OpenCode agent configuration must be an object")
        agent_name = "neyvia-harness"
        agents[agent_name] = {"description": "Neyvia bounded workflow executor", "mode": "primary",
                              "permission": {"task": "deny"}}
        if max_steps is not None:
            agents[agent_name]["steps"] = max_steps
        if instructions_file:
            prompt_file = Path(instructions_file).expanduser().resolve(strict=True)
            if not 1 <= prompt_file.stat().st_size <= 1_000_000:
                raise ValueError("System prompt file must contain at most 1 MB")
            # Use OpenCode's actual agent system-prompt channel. A file reference
            # avoids the Windows environment size limit for long saved prompts.
            agents[agent_name]["prompt"] = "{file:" + prompt_file.as_posix() + "}"
        # Neyvia owns delegation and exact route selection. A bounded child must
        # not silently start nested agents outside that graph and its budget.
        if operation_mode == "chat":
            agents[agent_name]["permission"] = dict(agents[own_agent]["permission"])  # where all of a read-only chat's rules are
        args.extend(["--agent", agent_name])
    elif own_agent:  # also when the person's settings name another agent as the one to start with
        args.extend(["--agent", own_agent])
    child_env["OPENCODE_CONFIG_CONTENT"] = json.dumps(config, separators=(",", ":"))
    return args, child_env


STOPPED = (130, -2)  # interrupted: the person's Stop, as a shell and as Python report it


def _attempt(args: list[str], child_env: dict[str, str], prompt: str, model: str) -> dict[str, Any]:
    """One `opencode run`: stream its JSON events as Neyvia events and return what happened."""
    # Transport user text as UTF-8 data, not a Windows command-line argument.
    # This also avoids quoting differences in Bun and the Windows argument limit.
    with tempfile.TemporaryFile() as prompt_input:
        prompt_input.write(prompt.encode("utf-8"))
        prompt_input.seek(0)
        child = subprocess.Popen(  # noqa: S603
            _popen_args(args),
            stdin=prompt_input,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            encoding="utf-8",
            errors="replace",
            bufsize=1,
            env=tool_discovery.agent_env(args[0], child_env),
            **hidden_windows_subprocess_kwargs(),
        )

    text_parts: list[str] = []
    step_text_parts: list[str] = []
    final_text_parts: list[str] = []
    payloads: list[dict[str, Any]] = []
    session_id = ""
    raw_tail: list[str] = []
    runtime_error = False
    last_finish = ""
    failure_detail = ""
    usage: dict[str, Any] = {"source": "provider-reported", "steps": 0}
    usage_steps: set[str] = set()
    refused: list[str] = []
    if child.stdout is not None:
        for raw_line in lines_or_stop(child, "OpenCode", refused):
            line = raw_line.strip()
            if not line:
                continue
            raw_tail.append(line)
            raw_tail = raw_tail[-6:]
            try:
                payload = json.loads(line)
            except json.JSONDecodeError:
                if "auto-rejecting" in line:
                    runtime_error = True
                    failure_detail = _compact(line)
                emit_event(
                    kind="runtime.output",
                    message=_compact(line),
                    status="running",
                    data={
                        "sourceKind": "real-runtime-output",
                        "captureMode": "fresh-runtime-command",
                        "model": model,
                        "runtime": "opencode",
                    },
                )
                continue
            if isinstance(payload, dict):
                payloads.append(payload)
                if payload.get("type") == "step_start":
                    step_text_parts = []
                if payload.get("type") == "error":
                    runtime_error = True
                    failure_detail = _compact(payload.get("error") or payload)
                event_session_id = _event_session_id(payload)
                if event_session_id:
                    session_id = event_session_id
                text = _event_text(payload)
                if text:
                    text_parts.append(text)
                    step_text_parts.append(text)
                part = payload.get("part") if isinstance(payload.get("part"), dict) else {}
                state = part.get("state") if isinstance(part.get("state"), dict) else {}
                if payload.get("type") == "step_finish":
                    last_finish = str(part.get("reason") or "")
                    if last_finish == "stop":
                        final_text_parts = list(step_text_parts)
                    step_id = str(part.get("id") or "")
                    if not step_id or step_id not in usage_steps:
                        if step_id:
                            usage_steps.add(step_id)
                        usage["steps"] += 1
                        tokens = part.get("tokens") if isinstance(part.get("tokens"), dict) else {}
                        cache = tokens.get("cache") if isinstance(tokens.get("cache"), dict) else {}
                        for key, value in {"inputTokens": tokens.get("input"), "outputTokens": tokens.get("output"),
                                           "reasoningTokens": tokens.get("reasoning"), "cacheReadTokens": cache.get("read"),
                                           "cacheWriteTokens": cache.get("write"), "cost": part.get("cost")}.items():
                            if isinstance(value, (int, float)) and not isinstance(value, bool) and value >= 0:
                                usage[key] = usage.get(key, 0) + value
                emit_event(
                    kind="runtime.progress",
                    message=_compact(text or state.get("title") or part.get("tool") or payload.get("type")),
                    data={
                        "sourceKind": "real-runtime-output",
                        "runtime": "opencode",
                        "model": model,
                        "externalRuntimeSessionId": session_id,
                        "processId": child.pid,
                        "eventType": payload.get("type"),
                        "tool": part.get("tool") if isinstance(part, dict) else None,
                        "toolStatus": state.get("status"),
                        **({"usage": dict(usage)} if payload.get("type") == "step_finish" else {}),
                    },
                )

    return_code = child.wait()
    if refused:
        runtime_error, failure_detail = True, refused[0]
    if last_finish and last_finish != "stop":
        runtime_error = True
        failure_detail = failure_detail or f"OpenCode stopped without a final answer (finish reason: {last_finish})."
    if runtime_error and return_code == 0:
        return_code = 1
    return {
        "returnCode": return_code,
        "sessionId": session_id,
        "payloads": payloads,
        "usage": usage,
        "text": "\n".join(part for part in (final_text_parts or text_parts) if part).strip(),
        "runtimeError": runtime_error,
        "failureDetail": failure_detail,
        "rawTail": raw_tail,
    }


def _add_usage(total: dict[str, Any], usage: dict[str, Any]) -> None:
    for key, value in usage.items():
        if key != "source" and isinstance(value, (int, float)) and not isinstance(value, bool):
            total[key] = total.get(key, 0) + value


def _coach_setup(child_env: dict[str, str], *, root: Path, model: str, kind: str) -> dict[str, Any]:
    """Point OpenCode at Neyvia's coach: its rules as instructions, its plugin for in-run hints."""
    from .opencode_coach import rules_for

    rules = rules_for(root, model, kind)
    home = root / ".agent_control" / "opencode-coach"
    body = "# Neyvia coach\n\n" + "\n".join(f"- {line}" for line in rules["rules"]) + "\n"
    digest = hashlib.sha256(body.encode("utf-8")).hexdigest()[:16]
    rules_path = home / "rules" / f"{digest}.md"
    rules_path.parent.mkdir(parents=True, exist_ok=True)
    if not rules_path.exists():
        rules_path.write_text(body, encoding="utf-8", newline="\n")
    config = json.loads(child_env.get("OPENCODE_CONFIG_CONTENT") or "{}")
    instructions = config.get("instructions") if isinstance(config.get("instructions"), list) else []
    config["instructions"] = [*instructions, rules_path.as_posix()]
    child_env["OPENCODE_CONFIG_CONTENT"] = json.dumps(config, separators=(",", ":"))
    # The rules name helper commands (python -m grant_agent.opencode_page_check): make this package importable there.
    child_env["PYTHONPATH"] = own_python_path(child_env.get("PYTHONPATH", ""))
    plugin = Path(__file__).resolve().parents[2] / "plugins" / "neyvia-opencode" / "coach.ts"
    plugged = False
    if plugin.is_file() and not child_env.get("OPENCODE_CONFIG_DIR"):
        # OpenCode installs its plugin SDK (about 60 MB, over a minute) into any config folder it is given, so the plugin
        # runs from one Neyvia-owned folder per user: installed once per OpenCode version, never the source tree or the
        # user's own config. Rules and lessons stay per root.
        config_home = Path(child_env.get("NEYVIA_OPENCODE_COACH_CONFIG") or Path.home() / ".neyvia" / "opencode-coach-config")
        target = config_home / "plugin" / "coach.ts"
        source = plugin.read_bytes()
        target.parent.mkdir(parents=True, exist_ok=True)
        if not target.is_file() or target.read_bytes() != source:
            target.write_bytes(source)
        child_env["OPENCODE_CONFIG_DIR"] = str(config_home)
        child_env["NEYVIA_COACH_KIND"] = kind
        plugged = True
    return {"rules": rules_path.as_posix(), "plugin": plugged, "ruleCount": len(rules["rules"]), "creative": rules["creative"]}


def _attempt_with_capacity(args, child_env, prompt, model, session_id):
    from .model_capacity import CONTINUE_TEXT, is_capacity, wait_for_cli_capacity
    attempts, total = [], {"source": "provider-reported", "steps": 0}
    while True:
        result = _attempt([*args, "--session", session_id] if session_id else args, child_env, prompt, model)
        session_id = result["sessionId"] or session_id
        result["sessionId"] = session_id
        result["capacityRetry"] = {"attempts": attempts, "sameSession": True, "model": model}
        _add_usage(total, result["usage"])
        reason = result["failureDetail"] or " ".join(result["rawTail"])
        if not (result["returnCode"] or result["runtimeError"]) or not is_capacity(reason):
            result["usage"] = total
            return result
        if not wait_for_cli_capacity(reason, attempts, model=model, session_id=session_id, emit=emit_event):
            result["returnCode"] = 130
            return result
        if session_id:
            prompt = CONTINUE_TEXT + " Reconcile any tool call without a completion receipt before taking further action."


def run_opencode(
    *,
    opencode_command: str,
    prompt: str,
    model: str = "",
    title: str = "",
    variant: str = "",
    mode: str = "mission",
    external_directories: list[str] | None = None,
    resume_session: str = "",
    max_steps: int | None = None,
    instructions_file: str = "",
    coach: bool = False,
    coach_rounds: int = 3,
    coach_kind: str = "",
    coach_root: str = "",
    neyvia_mcp_root: str = "",
    neyvia_mcp_session: str = "",
    project_root: str = "",
) -> int:
    operation_mode = "chat" if str(mode or "").strip().lower() == "chat" else "mission"
    from .project_programs import ProgramsWaiting
    neyvia_server = None
    if neyvia_mcp_root:
        from .harness_mcp import main_chat_server
        neyvia_server = main_chat_server(Path(neyvia_mcp_root), dict(os.environ), neyvia_mcp_session,
                                         "read-only" if operation_mode == "chat" else "workspace")
    try:
        args, child_env = _launch(
            opencode_command=opencode_command, model=model, title=title, variant=variant, operation_mode=operation_mode,
            external_directories=external_directories, max_steps=max_steps, instructions_file=instructions_file,
            neyvia_server=neyvia_server, project_root=project_root,
        )
    except ProgramsWaiting as why:
        for kind in ("runtime.error", "runtime.failed"):
            emit_event(kind=kind, message=str(why), status="failed")
        return 1
    coach_info: dict[str, Any] = {}
    if coach:
        from .opencode_coach import refine_kind

        coach_kind = refine_kind(prompt, coach_kind)
        coach_info = _coach_setup(child_env, root=Path(coach_root or os.getcwd()), model=model, kind=coach_kind)

    emit_event(
        kind="runtime.launch",
        message=f"OpenCode run started{f' with {model}' if model else ''}.",
        status="running",
        data={
            "sourceKind": "real-runtime-output",
            "captureMode": "fresh-runtime-command",
            "model": model,
            "runtime": "opencode",
            "operationMode": operation_mode,
            "maxSteps": max_steps,
            "readOnlyEnforcement": (
                "inline-deny-permissions" if operation_mode == "chat" else ""
            ),
            **({"coach": coach_info} if coach else {}),
        },
    )
    rounds = max(1, min(int(coach_rounds or 1), 6)) if coach else 1
    total: dict[str, Any] = {"source": "provider-reported", "steps": 0}
    session_id = resume_session
    turn_prompt = prompt
    previous = None
    previous_codes: list[str] = []
    history: list[dict[str, Any]] = []
    reviewed = False
    attempt: dict[str, Any] = {}
    stopped = answered = False
    texts: list[str] = []
    open_issues: list[dict[str, Any]] = []
    session_calls: list[dict[str, Any]] = []
    # Retryable provider trouble is waited out and resumed without spending a coach round: Flash's real runs on OpenCode Go
    # meet "Upstream request failed: Endpoint is unavailable" (429, isRetryable) mid-task.
    from .chat_run_control import chat_cancellation_requested
    from .model_capacity import wait_until
    waits = [float(w) for w in os.environ.get("NEYVIA_OPENCODE_RETRY_WAITS", "20,60,120").split(",") if w.strip()]
    retries_used = 0
    round_index = 0
    while round_index < rounds:
        round_index += 1
        attempt = _attempt_with_capacity(args, child_env, turn_prompt, model, session_id)
        stopped = attempt["returnCode"] in STOPPED
        # With or without the coach: on 21 Oct every raw run that died, died of this or of a temporary 429.
        if attempt["returnCode"] and not stopped and not attempt["payloads"] and retries_used < len(waits):
            from .opencode_coach import LOCAL_TRANSIENT

            if LOCAL_TRANSIENT.search(" ".join([*attempt["rawTail"], attempt["failureDetail"] or ""])):
                # OpenCode could not open its own database (another run held it): nothing ran, so start this round again.
                wait = min(waits[retries_used], 10.0)
                retries_used += 1
                emit_event(kind="runtime.coach", message=f"OpenCode's database was busy; starting again in {wait:g} s.", status="running",
                           data={"runtime": "opencode", "model": model, "round": round_index, "issues": [{"code": "busy"}], "stop": "",
                                 "retry": retries_used, "waitSeconds": wait, "externalRuntimeSessionId": session_id})
                if not wait_until(wait, chat_cancellation_requested):
                    attempt["returnCode"], stopped = 130, True
                    break
                round_index -= 1
                continue
        _add_usage(total, attempt["usage"])
        answered = answered or (attempt["returnCode"] == 0 and bool(attempt["text"]))
        session_id = attempt["sessionId"] or session_id
        if attempt["text"]:
            texts.append(attempt["text"])
        if stopped:
            break  # the person stopped this run: no temporary failure and no coach round starts it again
        if not coach:
            # No coach rounds here, but a temporary provider failure is still not the model's answer: wait and resume once
            # or twice, exactly as a coached run does. A key, quota or billing problem is never waited on.
            from .opencode_coach import PROVIDER_STOP, attempt_from_events, continuation, transient

            dropped = next((error for error in reversed(attempt_from_events(attempt["payloads"])["errors"])
                            if PROVIDER_STOP.search(error) and transient(error)), None)
            if dropped and not answered and retries_used < len(waits):
                wait = waits[retries_used]
                retries_used += 1
                emit_event(kind="runtime.coach", message=f"The provider dropped the request (temporary); resuming in {wait:g} s.",
                           status="running", data={"runtime": "opencode", "model": model, "round": round_index,
                                                   "issues": [{"code": "provider", "evidence": dropped, "transient": True}], "stop": "",
                                                   "retry": retries_used, "waitSeconds": wait, "externalRuntimeSessionId": session_id})
                if not wait_until(wait, chat_cancellation_requested):
                    attempt["returnCode"], stopped = 130, True
                    break
                round_index -= 1
                turn_prompt = continuation([{"code": "provider", "evidence": dropped, "transient": True}]) if session_id else prompt
                continue
            break
        from .opencode_coach import assess, attempt_from_events, continuation, progress

        facts = attempt_from_events(attempt["payloads"])
        # Judge the session so far: a run in this round can verify (or fail) an edit made in an earlier one.
        session_calls.extend(facts["calls"])
        open_issues = assess({**facts, "calls": list(session_calls)}, kind=coach_kind, reviewed=reviewed)
        codes = [issue["code"] for issue in open_issues]
        if "provider" not in codes:  # an expired key or a quota says nothing about how the model works
            history.append({"issues": codes, "resolved": [code for code in previous_codes if code not in codes]})
        provider = next((issue for issue in open_issues if issue["code"] == "provider"), None)
        if coach and provider and provider.get("transient") and retries_used < len(waits):
            wait = waits[retries_used]
            retries_used += 1
            emit_event(kind="runtime.coach", message=f"OpenCode Go dropped the request (temporary); resuming in {wait:g} s.",
                       status="running", data={"runtime": "opencode", "model": model, "round": round_index, "issues": open_issues,
                                               "stop": "", "retry": retries_used, "waitSeconds": wait,
                                               "externalRuntimeSessionId": session_id})
            if not wait_until(wait, chat_cancellation_requested):
                attempt["returnCode"], stopped = 130, True
                break
            round_index -= 1  # the provider's failure, not the model's: it costs no coach round
            turn_prompt = continuation([provider]) if session_id else prompt
            continue
        moved = progress(previous, facts)
        stop = ""
        if not open_issues:
            stop = "done"
        elif any(issue.get("final") for issue in open_issues):
            stop = "provider"
        elif not session_id:
            stop = "no-session"
        elif not moved:
            stop = "no-progress"
        elif round_index == rounds:
            stop = "rounds"
        emit_event(
            kind="runtime.coach",
            message=(f"Neyvia check, round {round_index}: " + (", ".join(codes) if codes else "finished")
                     + (f" (stopping: {stop})" if stop and stop != "done" else "")),
            status="running",
            data={"runtime": "opencode", "model": model, "round": round_index, "issues": open_issues,
                  "stop": stop, "externalRuntimeSessionId": session_id},
        )
        if stop:
            break
        reviewed = reviewed or "creative-review" in codes
        previous, previous_codes = facts, codes
        turn_prompt = continuation(open_issues)
    if coach and history:
        from .opencode_coach import Lessons

        try:
            Lessons(Path(coach_root or os.getcwd())).record(model, history)
        except OSError:
            pass
    return_code = attempt["returnCode"]
    if coach and return_code and not stopped and answered and not any(issue.get("final") for issue in open_issues):
        # A coach round that ran out of steps must not turn an answered task into a failed one.
        return_code = 0
        open_issues = [*open_issues, {"code": "stopped-late"}]
    assistant_text = texts[-1] if texts else ""
    unresolved = [issue for issue in open_issues if issue["code"] in ("failed-run", "unverified", "edit-failed", "stopped-late")]
    if coach and assistant_text and unresolved:
        # Say what is still open rather than letting a confident answer stand alone.
        notes = {"failed-run": "the last check still fails", "unverified": "the change was not run",
                 "edit-failed": "an edit did not apply", "stopped-late": "the last round stopped before its answer"}
        assistant_text += "\n\nNeyvia check: " + "; ".join(sorted({notes[issue["code"]] for issue in unresolved})) + "."
    event_data = {
        "sourceKind": "real-runtime-output",
        "captureMode": "fresh-runtime-command",
        "runtime": "opencode",
        "model": model,
        "externalRuntimeSessionId": session_id,
    }
    if attempt["runtimeError"] and return_code:
        emit_event(kind="runtime.error", message=attempt["failureDetail"] or "OpenCode runtime error",
                   status="failed", data=event_data)
    if assistant_text:
        emit_event(
            kind="runtime.model_message",
            message=assistant_text,
            status="running",
            data=event_data,
        )
    elif attempt["rawTail"]:
        emit_event(
            kind="runtime.output",
            message=_compact(" | ".join(attempt["rawTail"]), limit=900),
            status="failed" if return_code else "completed",
            data=event_data,
        )
    emit_event(kind="runtime.usage", message="OpenCode usage.", status="completed",
               data={**event_data, "usage": total, "rounds": len(history) or 1})
    emit_event(
        kind="runtime.finished" if return_code == 0 else "runtime.failed",
        message=(
            "OpenCode run completed."
            if return_code == 0
            else f"OpenCode run failed with exit code {return_code}."
        ),
        status="completed" if return_code == 0 else "failed",
        data=event_data,
    )
    return return_code


def _popen_args(args: list[str]) -> list[str]:
    if not args:
        return args
    resolved = tool_discovery.installed(args[0]) or args[0]  # never one that lies in the project
    launch_args = [resolved, *args[1:]]
    if os.name == "nt" and Path(resolved).suffix.lower() in {".bat", ".cmd", ".ps1"}:
        # npm's batch shim splits multiline prompts at cmd.exe boundaries and
        # expands shell metacharacters. Launch its payload directly instead.
        shim_dir = Path(resolved).parent
        executable = shim_dir / "node_modules" / "opencode-ai" / "bin" / "opencode.exe"
        if executable.is_file():
            return [str(executable), *args[1:]]
        launch = tool_discovery.launch_argv(resolved)
        if launch:
            return [*launch, *args[1:]]
        script = shim_dir / "node_modules" / "opencode-ai" / "bin" / "opencode"
        node = tool_discovery.installed("node")
        if script.is_file() and node:
            return [node, str(script), *args[1:]]
        raise RuntimeError(f"Neyvia does not know how {Path(resolved).name} starts OpenCode, so your message could reach it "
                           "changed. Nothing was sent. Remove OpenCode from the computer, install it again from Settings, Connections, "
                           "then try again.")
    return launch_args


def main(argv: list[str] | None = None) -> int:
    from .tool_discovery import never_from_this_folder
    never_from_this_folder()
    parser = argparse.ArgumentParser(description="Bridge OpenCode JSON output into Neyvia runtime events.")
    parser.add_argument("--opencode-command", default="opencode")
    parser.add_argument("--model", default="")
    parser.add_argument("--title", default="")
    parser.add_argument("--variant", default="")
    parser.add_argument("--mode", default="mission", choices=["chat", "mission"])
    parser.add_argument("--external-directory", action="append", default=[])
    parser.add_argument("--resume-session", default="")
    parser.add_argument("--max-steps", type=int)
    parser.add_argument("--instructions-file", default="")
    parser.add_argument("--coach", action="store_true",
                        help="Check each attempt and resume the same session until the work is run and finished.")
    parser.add_argument("--coach-rounds", type=int, default=3)
    parser.add_argument("--coach-kind", default="", help="Task kind from the task loop (ui_ux, creative, implementation, ...).")
    parser.add_argument("--neyvia-mcp-root", default="")
    parser.add_argument("--neyvia-mcp-session", default="")
    parser.add_argument("--project-root", default="", help="The project itself, when this folder is a copy of it.")
    parser.add_argument("--coach-root", default="", help="Workspace root for .agent_control/opencode-coach (default: cwd).")
    prompts = parser.add_mutually_exclusive_group(required=True)
    prompts.add_argument("--prompt")
    prompts.add_argument("--prompt-file", help="A one-shot file with the prompt.")
    prompts.add_argument("--prompt-stdin", action="store_true")
    args = parser.parse_args(argv)
    return run_opencode(
        opencode_command=args.opencode_command,
        prompt=(sys.stdin.read() if args.prompt_stdin
                else tool_discovery.read_prompt_file(args.prompt_file) if args.prompt_file else args.prompt),
        model=args.model,
        title=args.title,
        variant=args.variant,
        mode=args.mode,
        external_directories=args.external_directory,
        resume_session=args.resume_session,
        max_steps=args.max_steps,
        instructions_file=args.instructions_file,
        coach=args.coach,
        coach_rounds=args.coach_rounds,
        coach_kind=args.coach_kind,
        coach_root=args.coach_root,
        neyvia_mcp_root=args.neyvia_mcp_root,
        neyvia_mcp_session=args.neyvia_mcp_session,
        project_root=args.project_root,
    )


if __name__ == "__main__":
    raise SystemExit(main())

