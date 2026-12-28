"""Chat routing, CLI transports and durable turn persistence.

Resolve public-facade collaborators at call time to preserve existing patch
seams; this owner changes responsibility boundaries without changing policy.
"""
from __future__ import annotations

from contextlib import ExitStack, nullcontext
import os
from pathlib import Path
from typing import Any, Callable

from .harness_registry import harness_profile_allowed
from .saved_keys import company, for_program, record, without


def _backend_facade():
    from . import web_backend
    return web_backend


def _backend_pythonpath(env: dict[str, str]) -> str:
    """Launch Neyvia's child modules from the same release as the running service."""
    from .subprocess_utils import own_python_path
    return own_python_path(env.get("PYTHONPATH", ""))


def claude_session_exists(session_id: str, env: Any = None) -> bool:
    """True when Claude Code already keeps a transcript for this session id (in any project folder)."""
    import os

    env = env if env is not None else os.environ
    base = Path(str(env.get("CLAUDE_CONFIG_DIR") or "") or Path.home() / ".claude") / "projects"
    try:
        return any(base.glob(f"*/{session_id}.jsonl"))
    except OSError:
        return False


def _steered_messages(paths: tuple[Path, Path] | None) -> list[dict[str, Any]]:
    """The messages the model actually took into the finished turn, in order; removes the turn's steer files."""
    if not paths:
        return []
    import json

    def rows(path: Path) -> list[dict[str, Any]]:
        try:
            lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
        except OSError:
            return []
        out = []
        for line in lines:
            try:
                row = json.loads(line)
            except ValueError:
                continue
            if isinstance(row, dict):
                out.append(row)
        return out

    answers = {str(row["id"]): row for row in rows(paths[1]) if row.get("id")}
    accepted = {key: row for key, row in answers.items() if row.get("ok") is True}
    steered = [{"text": str(row.get("text") or "")[:20_000], "at": accepted[str(row.get("id"))].get("at"),
                "delivery": accepted[str(row.get("id"))].get("delivery") or "accepted"}
               for row in rows(paths[0]) if str(row.get("id") or "") in accepted]
    for path in paths:
        path.unlink(missing_ok=True)
    return steered


class WebBackendChatMixin:
    def _openclaw_provider_for_route(self, provider: object) -> str:
        _facade = _backend_facade()
        normalized = str(provider or "").strip().lower()
        if normalized == "openai":
            return "openai-codex"
        if normalized == "minimax":
            presence = _facade._provider_presence(
                ["minimax", "minimax-portal"],
                session_secrets=self.provider_secrets,
            )
            if presence.get("minimax-portal") and not presence.get("minimax"):
                return "minimax-portal"
            return "minimax"
        aliases = {
            "openai-codex": "openai-codex",
            "minimax-portal": "minimax-portal",
            "minimax-cn": "minimax",
            "anthropic": "anthropic",
            "openrouter": "openrouter",
            "opencon": "openrouter",
            "opencon-pro": "openrouter",
            "openconpro": "openrouter",
            "deepseek": "openrouter",
            "opencode-go": "opencode-go",
            "opencodego": "opencode-go",
            "gemini": "gemini",
            "huggingface": "huggingface",
            "zai": "zai",
            "kimi-coding": "kimi-coding",
            "kimi-coding-cn": "kimi-coding-cn",
            "kimi-code": "kimi-code",
            "claude-code": "claude-code",
            "grok-build": "grok-build",
        }
        return aliases.get(normalized, normalized)


    def _chat_route(self, payload: dict[str, Any]) -> dict[str, str]:
        _facade = _backend_facade()
        route = payload.get("route") if isinstance(payload.get("route"), dict) else {}
        runtime = str(payload.get("runtime") or payload.get("runtimeId") or route.get("runtimeId") or "").strip().lower()
        open_code = runtime in {"opencode", "open-code", "opencode-native", "opencode-go"}
        requested_provider = str(route.get("provider") or payload.get("provider") or "openai-codex").strip()
        provider = requested_provider if open_code else self._openclaw_provider_for_route(requested_provider)
        from .harness_registry import HARNESS_SPECS
        cli_runtimes = {spec.execution_adapter for spec in HARNESS_SPECS} - {"neyvia-agent", "codex", "opencode"}
        configured_cli = runtime in cli_runtimes | {"cursor-agent"} and "model" in route and not route.get("model")
        model = "" if configured_cli else _facade._normalize_chat_model(
            provider, str(route.get("model") or payload.get("model") or _facade.OPENAI_CODEX_DEFAULT_MODEL).strip())
        if not open_code and provider in {"minimax", "minimax-cn", "minimax-portal"} and model.lower() in {
            "minimax-m2.7",
            "minimax-m2.7-highspeed",
            "minimax/m2.7",
            "minimax/minimax-m2.7",
            "minimax/minimax-m2.7-highspeed",
        }:
            model = "MiniMax-M3"
        effort = str(route.get("effort") or payload.get("effort") or "high").strip().lower()
        role = str(route.get("role") or payload.get("role") or "executor").strip().lower()
        model_id = _facade._chat_model_id(provider, model)
        if open_code and model:
            # Catalog models may themselves contain a slash (for example a
            # vendor/model name). OpenCode still needs its selected provider
            # prefix, and saved prompt scopes use the unprefixed model ID.
            if model.startswith(provider + "/"):
                model = model[len(provider) + 1:]
            model_id = f"{provider}/{model}"
        output = {
            "provider": provider,
            "model": model,
            "model_id": model_id,
            "effort": effort if effort and effort != "default" else "high",
            "role": role,
        }
        from .proofs_e_wz import check_chat_route
        check_chat_route(payload, output)
        return output


    def _openclaw_agent_id(self, session_id: str, model_id: str) -> str:
        _facade = _backend_facade()
        digest = _facade.hashlib.sha1((model_id or session_id).encode("utf-8")).hexdigest()[:8]
        return _facade._safe_identifier(f"neyvia_chat_{session_id}_{digest}", "neyvia_chat_agent")[:64]


    def _prepare_openclaw_agent(
        self,
        *,
        command: str,
        workspace_path: Path,
        session_id: str,
        model_id: str,
        env: dict[str, str],
    ) -> tuple[str, list[dict[str, str]]]:
        _facade = _backend_facade()
        if not model_id:
            return "", []
        agent_id = self._openclaw_agent_id(session_id, model_id)
        setup_events: list[dict[str, str]] = []
        add_args = [
            command,
            "agents",
            "add",
            agent_id,
            "--workspace",
            str(workspace_path),
            "--model",
            model_id,
            "--non-interactive",
            "--json",
        ]
        set_args = [command, "models", "--agent", agent_id, "set", model_id]
        try:
            _facade._run_process(
                add_args,
                cwd=workspace_path,
                timeout=_facade.AGENT_CHAT_SETUP_TIMEOUT_SECONDS,
                extra_env=env,
            )
            setup_events.append(
                {
                    "kind": "runtime.agent_config",
                    "summary": f"OpenClaw agent {agent_id} configured for {model_id}.",
                    "status": "completed",
                }
            )
            return agent_id, setup_events
        except Exception as add_exc:  # noqa: BLE001 - fallback to existing agent model set
            setup_events.append(
                {
                    "kind": "runtime.agent_config",
                    "summary": f"OpenClaw agent add did not complete: {str(add_exc)[:180]}",
                    "status": "fallback",
                }
            )
        try:
            _facade._run_process(
                set_args,
                cwd=workspace_path,
                timeout=_facade.AGENT_CHAT_SETUP_TIMEOUT_SECONDS,
                extra_env=env,
            )
            setup_events.append(
                {
                    "kind": "runtime.agent_config",
                    "summary": f"OpenClaw existing agent {agent_id} set to {model_id}.",
                    "status": "completed",
                }
            )
            return agent_id, setup_events
        except Exception as set_exc:  # noqa: BLE001
            setup_events.append(
                {
                    "kind": "runtime.agent_config",
                    "summary": f"OpenClaw model setup failed: {str(set_exc)[:180]}",
                    "status": "failed",
                }
            )
            return "", setup_events


    def _run_openclaw_infer_chat(
        self,
        *,
        command: str,
        prompt: str,
        route: dict[str, str],
        workspace_path: Path,
        session_id: str,
        env: dict[str, str],
        timeout: int | None,
    ) -> dict[str, Any]:
        _facade = _backend_facade()
        model_id = route["model_id"]
        if _facade.tool_discovery.prompt_too_long(prompt):  # this mode has no input and reads no file
            raise RuntimeError("This message is too long to hand to OpenClaw on this computer. Nothing was sent. Shorten it, "
                               "or put the long part in a file of the project and say where it is.")
        args = [
            command,
            "infer",
            "model",
            "run",
            "--local",
            "--json",
            "--prompt",
            prompt,
        ]
        if model_id:
            args.extend(["--model", model_id])
        display_command = self._display_command(args)
        from .external_cli_bridge import _popen_args  # on Windows the launcher is a batch file: cmd.exe would cut the message
        result, stdout, _stderr, elapsed_ms = _facade._run_process_capture(
            _popen_args(args),
            cwd=workspace_path,
            timeout=timeout,
            extra_env=env,
        )
        reply = _facade._extract_model_reply(result)
        if not reply:
            raise RuntimeError("OpenClaw finished without a readable model reply.")
        now = _facade._utc_now()
        tool_timeline, files_changed, change_evidence_available = _facade._chat_runtime_evidence_from_process(
            result,
            stdout=stdout,
            now=now,
            elapsed_ms=elapsed_ms,
        )
        return {
            "reply": reply,
            "runtime": "openclaw",
            "sessionId": session_id,
            "route": {**route, "openclawMode": "infer"},
            "raw": result,
            "elapsedMs": elapsed_ms,
            "command": display_command,
            "toolTimeline": tool_timeline,
            "filesChanged": files_changed,
            "changeEvidenceAvailable": change_evidence_available,
        }


    def _run_openclaw_agent_chat(
        self,
        *,
        command: str,
        prompt: str,
        route: dict[str, str],
        workspace_path: Path,
        session_id: str,
        env: dict[str, str],
        timeout: int | None,
    ) -> dict[str, Any]:
        _facade = _backend_facade()
        model_id = route["model_id"]
        agent_id, setup_events = self._prepare_openclaw_agent(
            command=command,
            workspace_path=workspace_path,
            session_id=session_id,
            model_id=model_id,
            env=env,
        )
        thinking = route.get("effort") or "high"
        args = [
            command,
            "agent",
            "--session-id",
            session_id,
            "--message",
            _facade.tool_discovery.prompt_text(workspace_path, prompt),
            "--thinking",
            thinking,
            "--json",
        ]
        local_mode = str(
            _facade.os.environ.get("NEYVIA_OPENCLAW_AGENT_MODE")
            or _facade.os.environ.get("SYNTELOS_OPENCLAW_AGENT_MODE")
            or ""
        ).strip().lower()
        if local_mode == "local":
            args.append("--local")
        if agent_id:
            args[2:2] = ["--agent", agent_id]
        elif model_id:
            setup_summary = "; ".join(item["summary"] for item in setup_events[-2:])
            raise RuntimeError(
                f"OpenClaw model setup failed before chat execution for {model_id}. {setup_summary}"
            )
        display_command = self._display_command(args)
        from .external_cli_bridge import _popen_args  # on Windows the launcher is a batch file: cmd.exe would cut the message
        result, stdout, _stderr, elapsed_ms = _facade._run_process_capture(
            _popen_args(args),
            cwd=workspace_path,
            timeout=timeout,
            extra_env=env,
        )
        reply = _facade._extract_model_reply(result)
        if not reply:
            raise RuntimeError("OpenClaw finished without a readable model reply.")
        now = _facade._utc_now()
        tool_timeline, files_changed, change_evidence_available = _facade._chat_runtime_evidence_from_process(
            result,
            stdout=stdout,
            now=now,
            elapsed_ms=elapsed_ms,
        )
        setup_timeline = [
            {
                "kind": item["kind"],
                "at": now,
                "summary": item["summary"],
                "status": item["status"],
            }
            for item in setup_events
        ]
        return {
            "reply": reply,
            "runtime": "openclaw",
            "sessionId": session_id,
            "route": {**route, "openclawMode": "agent", "agentId": agent_id},
            "raw": result,
            "elapsedMs": elapsed_ms,
            "command": display_command,
            "toolTimeline": [*setup_timeline, *tool_timeline][-24:],
            "filesChanged": files_changed,
            "changeEvidenceAvailable": change_evidence_available,
        }


    def _run_openclaw_chat(self, payload: dict[str, Any]) -> dict[str, Any]:
        _facade = _backend_facade()
        prompt = self._main_chat_packet(payload, "openclaw")[0] + _facade._chat_prompt(payload)
        if str(payload.get("_permissionMode") or "read-only") == "read-only":
            from .external_cli_bridge import _read_only_prompt
            prompt = _read_only_prompt(prompt)  # as for Hermes
        env = self._provider_env()
        command = _facade.shutil.which("openclaw", path=env.get("PATH") or _facade.os.environ.get("PATH"))
        if not command:
            raise RuntimeError("OpenClaw is not on this computer. Set it up in Settings, Connections.")
        route = self._chat_route(payload)
        timeout = _facade._agent_chat_runtime_timeout_seconds(payload, route)
        workspace_path = _facade.Path(str(payload.get("workspacePath") or self.root)).expanduser()
        if not workspace_path.exists():
            workspace_path = self.root
        env = for_program(env, "openclaw", "", route["model_id"])
        workspace_id = _facade._safe_identifier(payload.get("workspaceId") or workspace_path.name, "workspace")
        session_id = _facade._safe_identifier(payload.get("sessionId") or f"neyvia_chat_{workspace_id}", "neyvia_chat")
        mode = str(
            payload.get("openclawMode")
            or payload.get("openclaw_mode")
            or _facade.os.environ.get("FLUXIO_OPENCLAW_CHAT_MODE")
            or "agent"
        ).strip().lower()
        if mode in {"infer", "model", "model-run"}:
            return self._run_openclaw_infer_chat(
                command=command,
                prompt=prompt,
                route=route,
                workspace_path=workspace_path,
                session_id=session_id,
                env=env,
                timeout=timeout,
            )
        return self._run_openclaw_agent_chat(
            command=command,
            prompt=prompt,
            route=route,
            workspace_path=workspace_path,
            session_id=session_id,
            env=env,
            timeout=timeout,
        )


    def _run_neyvia_chat(self, payload: dict[str, Any]) -> dict[str, Any]:
        # A local worker can be briefly idle between tool calls or while the
        # child starts. Keep its claim until this turn returns or raises.
        with ExitStack() as lifetime:
            return self._run_native_turn(payload, lifetime)

    def _run_native_turn(self, payload: dict[str, Any], lifetime: ExitStack) -> dict[str, Any]:
        _facade = _backend_facade()
        from .warm_sessions import startup_phase
        startup_started = _facade.time.perf_counter()
        startup_phase(payload, "native.enter", startup_started)
        workspace_path = _facade.Path(str(payload.get("workspacePath") or self.root)).expanduser()
        if not workspace_path.exists():
            workspace_path = self.root
        runtime_workspace = _facade.Path(
            str(payload.get("_profileWorkspacePath") or workspace_path)
        ).expanduser()
        if not runtime_workspace.exists():
            runtime_workspace = self.root
        # Native execution shares this backend's verified interpreter and active
        # source. A launcher on PATH may belong to an older dependency environment.
        launcher = [_facade.sys.executable, "-m", "grant_agent.neyvia_agent_cli"]
        from .local_models import REMOTE
        route = self._chat_route(payload)
        route["effort"] = str((payload.get("route") or {}).get("effort") or "default")
        runtime_timeout_seconds = _facade._agent_chat_runtime_timeout_seconds(payload, route)
        max_turns = _facade._agent_chat_max_turns(payload)
        model = str(route.get("model") or "").strip()
        if model.lower() in {"", "auto", "provider-selected", "route-selected", "codex"}:
            model = _facade.OPENAI_CODEX_DEFAULT_MODEL
        session_id = _facade._safe_identifier(
            payload.get("sessionId")
            or f"neyvia-ui-{_facade.uuid.uuid4().hex[:12]}",
            "neyvia-ui",
        )
        # Keep the classic composer contract intact. Only Native's chat role
        # already supplies this exact block in its system instructions.
        prompt_payload = {**payload, "_roleInstructionsInSystem": True}
        visual = ""
        if payload.get("_chatStagedFiles") and route.get("provider") == "local":
            from . import neyvia_metal, neyvia_metal_images
            if neyvia_metal.enabled() and model == neyvia_metal.MODEL:
                visual, context = neyvia_metal_images.manifest(payload["_chatStagedFiles"])
                if visual:
                    prompt_payload["_chatAttachmentContext"] = context
        if (payload.get("agentRole") or "chat") == "chat":
            from .chat_work import MAIN_CHAT_GUIDANCE
            context = str(payload.get("systemContext") or "")
            before, marker, after = context.partition(MAIN_CHAT_GUIDANCE + "\nCurrent chat id: ")
            if marker and (not before or before.endswith("\n")):
                prompt_payload["systemContext"] = before + "Current chat id: " + after
        has_history = _facade._native_session_has_history(runtime_workspace, session_id)
        prompt = _facade._chat_prompt({**prompt_payload, "_durableNativeHistory": has_history})
        continuation_prompt = prompt if has_history or not payload.get("history") else _facade._chat_prompt(
            {**prompt_payload, "_durableNativeHistory": True})
        startup_phase(payload, "native.prompt", startup_started)
        from .agent_questions import answer_pending_question
        from .memory_recall import visible_chat_text
        # Connected chat cards answer a named question through answer_pending.
        # An ordinary new message is not consent to whichever old question is
        # waiting in the workspace. Keep the legacy CLI-only behavior.
        chat_id = str(payload.get("conversationId") or "")
        try:
            host_chat = bool(chat_id and self.conversation_store.get_conversation(chat_id))
        except KeyError:
            host_chat = False
        if not host_chat:
            answer_pending_question(runtime_workspace, session_id, visible_chat_text(str(payload.get("message") or "")))
        from .agent_prompt_library import compiled_role_prompt, ROLES
        role = str(payload.get("agentRole") or "chat")
        role = role if role in ROLES else "chat"
        instructions = str(payload.get("_systemInstructions") or compiled_role_prompt(runtime_workspace, role, **_facade._chat_prompt_scope({**payload, "route": route})))
        from .orchestration_planner import instruction_file
        instruction_path, instruction_hash = instruction_file(self.root, runtime_workspace, payload, instructions)
        startup_phase(payload, "native.instructions", startup_started)
        # A Windows command line stops at 32,767 characters, so the prompt travels in a one-shot file the CLI deletes.
        from .project_privacy import private_folder
        private_folder(runtime_workspace / ".neyvia")
        prompt_path = private_folder(runtime_workspace / ".agent_control") / "neyvia_agent" / "prompts" / f"{_facade.uuid.uuid4().hex}.txt"
        prompt_path.parent.mkdir(parents=True, exist_ok=True)
        request_path = prompt_path.with_suffix(".request.txt")
        continuation_path = prompt_path.with_suffix(".continuation.txt")
        args = [
            *launcher,
            f"--prompt-file={prompt_path}",
            f"--authored-request-file={request_path}",
            "--continuation-prompt-file", str(continuation_path),
            "--root",
            str(workspace_path),
            "--session-id",
            session_id,
            "--model",
            model,
            "--provider-id", "local" if route.get("provider") in REMOTE else str(route.get("provider") or ""),  # the same server is asked
            "--reasoning-effort",
            route["effort"],
            "--control-root",
            str(runtime_workspace),
            "--max-turns",
            str(max_turns) if max_turns is not None else "unlimited",
            "--json",
            "--agent-role", role,
            "--permission-mode", str(payload.get("_permissionMode") or "read-only"),
            "--instructions-file", str(instruction_path),
        ]
        if runtime_timeout_seconds is not None:
            # Leave time inside the caller-requested outer deadline to clean up
            # the runtime child and write its durable receipt.
            args.extend(["--timeout-seconds", str(max(1, runtime_timeout_seconds - 30))])
        if payload.get("goalMode") is True:
            args.append("--goal-mode")
        if role != "chat" or not payload.get("enableSpecialists"):
            args.append("--no-specialists")
        if payload.get("maxOutputTokens"):
            args.extend(["--max-output-tokens", str(int(payload["maxOutputTokens"]))])
        profile_id = str(
            payload.get("harnessProfileId") or payload.get("harness_profile_id") or ""
        ).strip()
        profile = _facade.resolve_harness_profile(runtime_workspace, "neyvia-agent", profile_id)
        selected_provider = str(route.get("provider") or "").lower()
        provider_env = self._provider_env()
        if profile and selected_provider and str(profile.get("providerId") or "").lower() != selected_provider:
            if profile_id:
                raise RuntimeError("The selected native connection profile does not match the requested provider.")
            profile = None
        if profile and not harness_profile_allowed(runtime_workspace, profile, chosen=bool(profile_id)):
            profile = None
        profile_env = _facade.harness_gateway_environment(
            runtime_workspace,
            "neyvia-agent",
            profile_id,
            provider_env,
        ) if profile else {}
        if profile:
            base_url = str(profile.get("baseUrl") or "").strip()
            credential_env = str(profile.get("credentialEnv") or "").strip()
            compatibility = str(profile.get("compatibilityMode") or "").strip().lower()
            if base_url:
                args.extend(["--base-url", base_url])
            if credential_env:
                args.extend(["--api-key-env", credential_env])
            if compatibility == "openai-compatible":
                args.extend(["--transport", "chat-completions"])
            elif compatibility == "anthropic-gateway":
                args.extend(["--transport", "anthropic-messages"])
        gemini_env: dict[str, str] = {}
        if not profile:
            provider = str(route.get("provider") or "").lower()
            if provider == "gemini":
                # Google's OpenAI-compatible endpoint with Sign in with Google or the AI Studio key (gemini_google.py).
                from .gemini_google import native_route as _gemini_route
                gemini = _gemini_route(self.root, str(provider_env.get("GEMINI_API_KEY") or ""))
                args.extend(gemini["args"])
                gemini_env = gemini["env"]
            elif provider == "local" or provider in REMOTE:
                # A model served on this computer (local_models.py): no key, its real window, nothing sent to the cloud.
                from .local_models import native_route as _local_route
                on_event = payload.get("_onRuntimeEvent")
                local = _local_route(self.root, model, lifetime=lifetime, progress=lambda line: on_event({
                    "kind": "runtime.progress", "message": line, "data": {"eventType": "local_model.loading"}})
                    if callable(on_event) else None)
                args.extend(local["args"])
                route["provider"] = local.get("provider", provider)  # where it really runs: the chat's record says so from now on
                gemini_env = local["env"]
            elif provider in {"opencode-go", "opencodego"}:
                args.extend(_facade.native_go_transport_args(model))
            elif provider == "anthropic":
                args.extend(["--transport", "anthropic-messages"])
            elif provider not in {"", "openai", "openai-codex", "responses-compatible"}:
                raise RuntimeError(f"Configure a Neyvia Native connection profile for provider '{provider}' in Connection settings.")
        if bool(payload.get("_allowMutation")):
            args.append("--allow-mutations")
        native_tools = payload.get("_nativeMutationTools")
        if native_tools is not None and not isinstance(native_tools, (list, tuple)):
            raise ValueError("Native mutation grants must be a list or tuple of tool identifiers")
        if native_tools is not None and len(native_tools) == 0:
            args.append("--no-native-mutation-tools")
        else:
            for tool in native_tools or ():
                args.extend(["--native-mutation-tool", str(tool)])
        display_args = list(args)
        display_args[len(launcher)] = "<prompt>"
        display_args[len(launcher) + 1] = "<authored-request>"
        env = without(_facade.runtime_subprocess_env(runtime_workspace))
        chosen = selected_provider or str((profile or {}).get("providerId") or "")
        # A connection of the person's own brings its key itself; it is the model's, not for the project's commands.
        env.update(without(provider_env) if profile and not company(chosen) else for_program(provider_env, "neyvia-agent", chosen))
        env.update(profile_env)
        env.update(gemini_env)
        given = {**profile_env, **gemini_env}
        env = record(env, [(chosen, name) for name in given if name.endswith(("_API_KEY", "_TOKEN"))])
        # An ambient environment value must never select attachments.
        env["NEYVIA_METAL_MEDIA_ONCE"] = ""
        if visual:
            if env.get("NEYVIA_METAL_IMAGES") != "1":
                raise RuntimeError("The local image encoder is unavailable. Verify files in Local models.")
            env["NEYVIA_METAL_MEDIA_ONCE"] = visual
        from .model_toolbelt import belt_env, bounded_advice  # the measured toolbelt orders, never gates, tool search
        belt_state, belt = bounded_advice(lambda: belt_env(self.root, model))
        if belt_state == "ready":
            env.update(belt)
        startup_phase(payload, "native.toolbelt." + belt_state, startup_started)
        from .orchestration_planner import execution_guidance, PLANNER_GUIDANCE
        planning_requested = execution_guidance(str(payload.get("message") or ""), bool(payload.get("_approvalAvailable"))) == PLANNER_GUIDANCE
        env["NEYVIA_PLAN_APPROVAL_AVAILABLE"] = "1" if planning_requested else "0"
        startup_phase(payload, "native.environment", startup_started)
        stream_turn_id = str(payload.get("assistantTurnId") or "")
        # These private per-turn values are assigned by the owning controller,
        # never inherited from a previous warm-worker command or model body.
        env.pop('NEYVIA_NATIVE_TURN_ID', None)
        env.pop('NEYVIA_NATIVE_STATE_ROOT', None)
        env.pop('NEYVIA_CHANGE_RECORD', None)
        from .chat_changes import record_path
        if changes := record_path(self.root, payload.get("conversationId"), stream_turn_id):
            env['NEYVIA_CHANGE_RECORD'] = str(changes)  # the files this turn changes, for undo
        if stream_turn_id and selected_provider == 'openai-codex':
            from .chat_run_control import expect_codex_inventory
            expect_codex_inventory(self.root, stream_turn_id, session_id)
            env['NEYVIA_NATIVE_TURN_ID'] = stream_turn_id
            env['NEYVIA_NATIVE_STATE_ROOT'] = str(self.root)
        from .chat_stream import chat_steer_paths
        steer_paths = chat_steer_paths(self.root, stream_turn_id) if stream_turn_id else None
        if stream_turn_id:
            env["NEYVIA_STREAM_EVENTS"] = "1"
        if steer_paths:
            # Messages sent while this turn runs go to the model with turn/steer (connected_sessions/neyvia.py steer).
            steer_paths[0].parent.mkdir(parents=True, exist_ok=True)
            for stale in steer_paths:
                stale.unlink(missing_ok=True)
            env["NEYVIA_STEER_INBOX"], env["NEYVIA_STEER_ACK"] = str(steer_paths[0]), str(steer_paths[1])
        # Proof belongs to the parent conversation, even when execution uses a
        # separate workspace and a runtime-specific session identifier.
        proof_conversation = str(payload.get("parentSessionId") or payload.get("conversationId") or "")
        try:
            self.conversation_store.get_conversation(proof_conversation)
        except KeyError:
            proof_conversation = ""
        env["NEYVIA_PROOF_CONVERSATION_ID"] = proof_conversation
        env["NEYVIA_QUESTION_ROOT"] = str(self.root) if proof_conversation else ""
        from .neyvia_memory_tools import chat_context
        from .warm_sessions import launch_memory
        memory_path = prompt_path.with_suffix(".memory.json")
        env["NEYVIA_PROOF_ROOT"] = str(self.root) if proof_conversation else ""
        # Keep the stable launcher bound to the active backend candidate. A
        # workspace checkout can lag behind a just-published release, and must
        # not silently supply an older CLI parser for newly selected transports.
        # Workspace sessions keep their own history; model metadata/preferences
        # belong to the app's catalog root and must travel to the native child.
        env["NEYVIA_CONTEXT_CATALOG_ROOT"] = str(self.root)
        env["PYTHONPATH"] = _backend_pythonpath(env)
        from .chat_stream import append_chat_stream
        startup_phase(payload, "native.dispatch", startup_started)
        refused = False  # the company did not accept the key: its card in Connections is read again
        try:
            # Create one-shot files only after route and attachment checks.
            prompt_path.write_text(prompt, encoding="utf-8", newline="\n")
            request_path.write_text(visible_chat_text(str(payload.get("message") or "")), encoding="utf-8", newline="\n")
            continuation_path.write_text(continuation_prompt, encoding="utf-8", newline="\n")
            env.update(launch_memory(self.root, workspace_path, memory_path, lambda: chat_context(self.root, self.username, workspace_path,
                str(payload.get('message') or ''), str(payload.get('userTurnId') or stream_turn_id),
                'person' if WebBackendChatMixin._typed_turn() else 'overseer')))
            from .warm_sessions import capture, launch_agent_binding
            binding_path = prompt_path.with_suffix(".binding")
            with launch_agent_binding(self.root, workspace_path, binding_path,
                    permission_mode=str(payload.get("_permissionMode") or "read-only"),
                    native_mutation_tools=native_tools, role=role) as private_env:
                env.update(private_env)
                result, stdout, _stderr, elapsed_ms = capture(
                    args,
                    cwd=workspace_path,
                    timeout=runtime_timeout_seconds,
                    extra_env=env,
                    on_event=(lambda event: append_chat_stream(self.root, stream_turn_id, event)) if stream_turn_id else None,
                )
            refused = (result.get("recovery") or {}).get("code") in {"provider_credential_rejected", "provider_key_expired"}
        except RuntimeError as exc:  # the key was asked about before the first request, and that ended the run
            refused = "did not accept your key" in str(exc)
            raise
        finally:
            if refused and not profile:
                from .neyvia_connections import key_refused_in_a_chat
                key_refused_in_a_chat(self, selected_provider)
            prompt_path.unlink(missing_ok=True)  # the CLI normally removes it; not if it never started
            request_path.unlink(missing_ok=True)
            continuation_path.unlink(missing_ok=True)
            memory_path.unlink(missing_ok=True)
            steered = _steered_messages(steer_paths)
        exact_paste = selected_provider == "local" and result.get("exactPastedReply") is True
        reply = str(result.get("output") or "")
        if not reply.strip():
            raise RuntimeError("Neyvia Agent finished without a readable model reply.")
        now = _facade._utc_now()
        tool_timeline, files_changed, change_evidence_available = _facade._chat_runtime_evidence_from_process(
            result,
            stdout=stdout,
            now=now,
            elapsed_ms=elapsed_ms,
        )
        return {
            "reply": reply if exact_paste else reply.strip(),
            **({"exactPastedReply": True} if exact_paste else {}),
            "runtime": "neyvia-agent",
            "status": result.get("status") or "completed",
            "messageKind": result.get("messageKind"),
            "pendingQuestions": result.get("pendingQuestions") or [],
            "goalLoop": result.get("goalLoop"),
            # turn_loop.py: the observed proof (finish card) and a slim loop receipt (what was caught, sent back, checked).
            **({"proof": result["proof"]} if isinstance(result.get("proof"), dict) else {}),
            **({"turnCompletion": {key: result["turnCompletion"].get(key) for key in ("doneStatus", "verifiedOutcome", "proof", "turnLoop")}}
               if isinstance(result.get("turnCompletion"), dict) else {}),
            "promptHash": result.get("promptHash") or instruction_hash,
            "sessionId": session_id,
            "externalRuntimeSessionId": str(
                result.get("externalRuntimeSessionId") or ""
            ),
            "route": {
                **route,
                "provider": str(
                    (profile or {}).get("providerId")
                    or route.get("provider")
                    or (result.get("provider") or {}).get("kind")
                    or "responses-compatible"
                ),
                "model": model,
                "model_id": model,
                "transport": str(
                    (result.get("provider") or {}).get("transport") or "auto"
                ),
            },
            "raw": result,
            "elapsedMs": elapsed_ms,
            "runtimeTimeoutSeconds": runtime_timeout_seconds,
            "maxTurns": max_turns,
            "command": self._display_command(display_args),
            "toolTimeline": tool_timeline,
            "filesChanged": files_changed,
            "changeEvidenceAvailable": change_evidence_available,
            "receiptPath": str(result.get("receiptPath") or ""),
            "recovery": result.get("recovery"),
            "transportTiming": result.get("transportTiming"),
            "steeredMessages": steered,
        }


    def _main_chat_packet(self, payload: dict[str, Any], program: str, *, remembers: bool = False,
                          tools: bool = False) -> tuple[str, Callable[[], None]]:
        """In the main chat: what the other chats did, to put in front of this program's message as Neyvia's own agent
        gets it, and what to call once the program answered. In every other chat there is nothing to tell."""
        from . import main_chat
        session_id = str(payload.get("conversationId") or payload.get("sessionId") or "")
        if not main_chat.is_main(self.root, session_id):
            return "", lambda: None
        from .chat_sharing import reader
        route = payload.get("route") if isinstance(payload.get("route"), dict) else {}
        asked = "|".join([program, str(route.get("provider") or payload.get("provider") or ""), str(route.get("model") or payload.get("model") or "")])
        text, count = main_chat.program_packet(self.root, session_id, program, remembers=remembers, tools=tools, reader=reader(self.root, asked))
        return text + "\n" if text else "", lambda: main_chat.told(self.root, session_id, program, count)


    def _main_chat_tools(self, payload: dict[str, Any]):
        """This turn's own Neyvia grant for a program that answers in the main chat, as Neyvia's own agent gets it; None in
        every other chat, or where no running service can check the calls."""
        from . import main_chat
        from .warm_sessions import _prepared_agent_run, launch_agent_binding
        prepared = _prepared_agent_run.get()
        if (prepared is None or not os.environ.get("NEYVIA_UI_BACKEND_URL")
                or not main_chat.is_main(self.root, str(payload.get("conversationId") or payload.get("sessionId") or ""))):
            return None
        broker, run_id, _session_id, folder = prepared
        with broker._lock:
            if broker._live.get(run_id) is None:
                return None
        from uuid import uuid4
        return launch_agent_binding(self.root, Path(folder),
            self.root / ".agent_control" / "cli-tool-bindings" / (uuid4().hex + ".binding"),
            permission_mode=str(payload.get("_permissionMode") or "read-only"),
            native_mutation_tools=payload.get("_nativeMutationTools"), role="chat")


    def _run_codex_chat(self, payload: dict[str, Any]) -> dict[str, Any]:
        _facade = _backend_facade()
        prompt_root = _facade.Path(str(payload.get("_profileWorkspacePath") or payload.get("workspacePath") or self.root))
        prompt_role = str(payload.get("agentRole") or "chat")
        from .agent_prompt_library import compiled_role_prompt, has_authored_prompt, ROLES
        prompt_role = prompt_role if prompt_role in ROLES else "chat"
        base_instructions = str(payload.get("_systemInstructions") or "")
        if not base_instructions and has_authored_prompt(prompt_root, prompt_role, **_facade._chat_prompt_scope(payload)):
            base_instructions = compiled_role_prompt(prompt_root, prompt_role, **_facade._chat_prompt_scope(payload))
        prompt = _facade._chat_prompt({**payload, "_roleInstructionsInSystem": True}) if base_instructions else _facade._chat_prompt(payload)
        env = self._provider_env()
        command = _facade._resolve_codex_cli()
        if not command:
            raise RuntimeError("Codex is not on this computer. Set it up in Settings, Connections.")
        codex_home = _facade._codex_home_path()
        env = for_program({**env, "CODEX_HOME": str(codex_home)}, "codex")
        route = self._chat_route(payload)
        requested_model = str(route.get("model") or "").strip()
        codex_model = (
            _facade.OPENAI_CODEX_DEFAULT_MODEL
            if requested_model.lower() in {"", "codex", "openai-codex"}
            else requested_model
        )
        route = {**route, "model": codex_model}
        runtime_timeout_seconds = _facade._agent_chat_runtime_timeout_seconds(payload, route)
        workspace_path = _facade.Path(str(payload.get("workspacePath") or self.root)).expanduser()
        if not workspace_path.exists():
            workspace_path = self.root
        tmp_dir = self.root / ".agent_control" / "tmp"
        tmp_dir.mkdir(parents=True, exist_ok=True)
        with _facade.tempfile.NamedTemporaryFile(prefix="codex-chat-", suffix=".txt", dir=str(tmp_dir), delete=False) as output_file:
            output_path = _facade.Path(output_file.name)
        try:
            args = [
                command,
                "exec",
                "--model",
                codex_model,
                "--config",
                f'model_reasoning_effort="{route["effort"]}"',
                "--skip-git-repo-check",
                "--output-last-message",
                str(output_path),
                "--json",
                "-",
            ]
            if base_instructions:
                canonical_instructions = base_instructions.replace("\r\n", "\n").replace("\r", "\n")
                args[args.index("-", args.index("--json")):] = [
                    "--config", "base_instructions=" + _facade.json.dumps(canonical_instructions),
                    "--config", 'developer_instructions=""',
                    "-",
                ]
            permission_mode = str(payload.get("_permissionMode") or "read-only")
            prompt_index = args.index("-", args.index("--json"))
            if permission_mode == "full-access":
                # This flag intentionally removes Codex's host sandbox and all
                # command approval prompts. It is used only after the operator
                # explicitly selected full access for this chat.
                args.insert(prompt_index, "--dangerously-bypass-approvals-and-sandbox")
            else:
                sandbox_args = ["--sandbox", "workspace-write" if permission_mode == "workspace" else "read-only"]
                args[prompt_index:prompt_index] = sandbox_args
            tools_binding = None
            if payload.get("_onRuntimeEvent"):
                from .neyvia_agent import _codex_neyvia_mcp_args
                parent_conversation = str(payload.get("parentSessionId") or "")
                try:
                    self.conversation_store.get_conversation(parent_conversation)
                except KeyError:
                    parent_conversation = ""
                tools_binding = self._main_chat_tools(payload)
                tools_root, tools_mode = workspace_path, {}
                if tools_binding is not None:
                    from .warm_sessions import _prepared_agent_run
                    tools_root, tools_mode = _facade.Path(_prepared_agent_run.get()[3]), {"permission_mode": permission_mode}
                args = args[:-1] + _codex_neyvia_mcp_args(
                    tools_root, read_only=not bool(payload.get("_allowMutation")),
                    session_id=str(payload.get("sessionId") or ""),
                    proof_root=self.root if parent_conversation else None,
                    proof_conversation_id=parent_conversation, **tools_mode,
                ) + ["-"]
            prompt = self._main_chat_packet(payload, "codex", tools=tools_binding is not None)[0] + prompt
            broker_binding = _facade._codex_loopback_broker_binding()
            if broker_binding is not None:
                prompt_stdin = args.pop()
                args.extend(
                    [
                        "--config",
                        f'model_providers.neyvia_cliproxy.name={_facade.json.dumps("Neyvia CLIProxy")}',
                        "--config",
                        f'model_providers.neyvia_cliproxy.base_url={_facade.json.dumps(broker_binding["base_url"])}',
                        "--config",
                        f'model_providers.neyvia_cliproxy.env_key={_facade.json.dumps(broker_binding["credential_env"])}',
                        "--config",
                        'model_providers.neyvia_cliproxy.wire_api="responses"',
                        "--config",
                        'model_provider="neyvia_cliproxy"',
                    ]
                )
                args.append(prompt_stdin)
            from .project_programs import codex_arguments
            sandbox = args[args.index("--sandbox") + 1] if "--sandbox" in args else "danger-full-access"
            trust, own_text = codex_arguments(None, workspace_path, sandbox, str(payload.get("sessionId") or ""), command,
                                              project=payload.get("_profileWorkspacePath"))
            args[-1:-1] = [*trust, *(["--config", "developer_instructions=" + _facade.json.dumps(own_text)] if own_text else [])]
            display_command = self._display_command(args[:-1] + ["<prompt:stdin>"])
            runtime_observation = {}
            def observe_codex(event):
                data = event.get("data") or {}
                if data.get("processId"):
                    runtime_observation["processId"] = data["processId"]
                if data.get("externalRuntimeSessionId"):
                    runtime_observation["externalRuntimeSessionId"] = data["externalRuntimeSessionId"]
                if event.get("kind") == "runtime.error":
                    runtime_observation["error"] = event.get("message")
                if payload.get("_onRuntimeEvent"):
                    payload["_onRuntimeEvent"](event)
            with tools_binding or nullcontext({}) as private_env:
                for name, value in private_env.items():  # Codex starts the tool server itself, with only what its settings name
                    args[-1:-1] = ["--config", f"mcp_servers.neyvia.env.{name}={_facade.json.dumps(value)}"]
                result, stdout, _stderr, elapsed_ms = _facade._run_process_capture(
                    args,
                    cwd=workspace_path,
                    timeout=runtime_timeout_seconds,
                    extra_env=env,
                    stdin_text=prompt,
                    on_event=observe_codex,
                    event_format="codex",
                )
            if runtime_observation.get("error"):
                raise RuntimeError(str(runtime_observation["error"]))
            reply = ""
            try:
                reply = output_path.read_text(encoding="utf-8").strip()
            except OSError:
                reply = ""
            if not reply:
                reply = _facade._extract_model_reply(result)
            if not reply:
                raise RuntimeError("Codex finished without a readable model reply.")
            now = _facade._utc_now()
            tool_timeline, files_changed, change_evidence_available = _facade._chat_runtime_evidence_from_process(
                result,
                stdout=stdout,
                now=now,
                elapsed_ms=elapsed_ms,
            )
            return {
                "reply": reply,
                "runtime": "codex",
                "externalRuntimeSessionId": runtime_observation.get("externalRuntimeSessionId"),
                "processId": runtime_observation.get("processId"),
                "sessionId": _facade._safe_identifier(payload.get("sessionId") or "neyvia_chat"),
                "route": route,
                "raw": result,
                "elapsedMs": elapsed_ms,
                "runtimeTimeoutSeconds": runtime_timeout_seconds,
                "command": display_command,
                "toolTimeline": tool_timeline,
                "filesChanged": files_changed,
                "changeEvidenceAvailable": change_evidence_available,
            }
        finally:
            try:
                output_path.unlink(missing_ok=True)
            except OSError:
                pass


    def _run_hermes_chat(self, payload: dict[str, Any]) -> dict[str, Any]:
        _facade = _backend_facade()
        from .hermes_subscription_route import PROVIDER as subscription_provider, require_subscription_route
        from .agent_prompt_library import compiled_role_prompt, has_authored_prompt, ROLES
        from .hermes_integration import CHECKOUT, hermes_start
        prompt_root = _facade.Path(str(payload.get("_profileWorkspacePath") or payload.get("workspacePath") or self.root))
        role = str(payload.get("agentRole") or "chat")
        role = role if role in ROLES else "chat"
        instructions = str(payload.get("_systemInstructions") or "")
        if not instructions and has_authored_prompt(prompt_root, role, **_facade._chat_prompt_scope(payload)):
            instructions = compiled_role_prompt(prompt_root, role, **_facade._chat_prompt_scope(payload))
        instructions = instructions.replace("\r\n", "\n").replace("\r", "\n")
        prompt = _facade._chat_prompt({**payload, "_roleInstructionsInSystem": True}) if instructions else _facade._chat_prompt(payload)
        env = self._provider_env()
        command = _facade.shutil.which("hermes", path=env.get("PATH") or _facade.os.environ.get("PATH"))
        route = self._chat_route(payload)
        raw_route = payload.get("route") if isinstance(payload.get("route"), dict) else {}
        routed_model = str(route.get("model") or "").strip()
        explicit_model = str(raw_route.get("model") or payload.get("model") or "").strip()
        hermes_model = routed_model or explicit_model
        explicit_provider = str(raw_route.get("provider") or payload.get("provider") or "").strip()
        hermes_provider = str(route.get("provider") or "").strip()
        if explicit_provider == "hermes":
            explicit_provider = hermes_provider = ""  # The catalog's configured provider, selected by Hermes itself.
            hermes_model = hermes_model if explicit_model else ""  # Neyvia's own default is an OpenAI model name.
        if hermes_provider.lower() in _facade.HERMES_RUNTIME_PROVIDER_ALIASES:
            hermes_provider = str(
                _facade.os.environ.get("FLUXIO_HERMES_DEFAULT_PROVIDER") or "openai-codex"
            ).strip() or "openai-codex"
        if hermes_provider == "minimax-portal":
            hermes_provider = "minimax-oauth"
        if hermes_provider == subscription_provider:
            from .hermes_subscription_route import subscription_environment
            env = {**subscription_environment(self.root), **env}
            require_subscription_route(self.root, payload, env)
            from .runtimes.base import runtime_which
            command = runtime_which("hermes", self.root)
        prompt = self._main_chat_packet(payload, "hermes")[0] + prompt
        if str(payload.get("_permissionMode") or "read-only") == "read-only":
            from .external_cli_bridge import _read_only_prompt
            prompt = _read_only_prompt(prompt)  # it has no such mode of its own: read_only_note says so in the chat
        prompt = _facade.tool_discovery.prompt_text(prompt_root, prompt, wsl=not command)
        native_args = ["hermes", "chat", "-q", prompt, "-Q"]
        if hermes_model:
            native_args.extend(["--model", hermes_model])
        if (explicit_provider or hermes_provider == subscription_provider) and hermes_provider:
            native_args.extend(["--provider", hermes_provider])
        if str(payload.get("_permissionMode") or "read-only") == "full-access":
            # Hermes otherwise prompts before dangerous shell actions, which
            # cannot be answered by Neyvia's non-interactive process runner.
            native_args.append("--yolo")
        if command:
            args = [command, *native_args[1:]]
            if instructions:
                instruction_hash = _facade.hashlib.sha256(instructions.encode("utf-8")).hexdigest()
                from .project_privacy import private_folder
                instruction_path = private_folder(prompt_root / ".agent_control") / "neyvia_agent" / "instructions" / f"{instruction_hash}.txt"
                instruction_path.parent.mkdir(parents=True, exist_ok=True)
                if not instruction_path.exists():
                    instruction_path.write_text(instructions, encoding="utf-8", newline="\n")
                # The managed shim normally selects this home. Direct Python
                # launch must preserve it so plugins/auth use the same profile.
                command_home = _facade.Path(command).resolve().parent.parent
                if not (env.get("HERMES_HOME") or _facade.os.environ.get("HERMES_HOME")) and command_home.name == ".hermes" \
                        and not (command_home.parent / "hermes_bootstrap.py").is_file():  # that one lies in Hermes' own code
                    env = {**env, "HERMES_HOME": str(command_home)}
                python, own_words, own_settings = hermes_start(command, env)
                env = {**env, **own_settings}  # the start script is left out, what it sets is not
                args = [str(python), *(["-I"] if CHECKOUT in own_settings else []), str(_facade.Path(__file__).with_name("hermes_prompt_bridge.py")),
                        str(instruction_path), instruction_hash, *own_words, *native_args[1:]]
        elif _facade._wsl_has_command("hermes"):
            if instructions:
                raise RuntimeError("Hermes is only in the Linux part of this PC (WSL), where it cannot take this chat's instructions. "
                                   "Install Hermes on Windows itself, or choose another agent.")
            wsl_command = f'export PATH="$HOME/.local/bin:$PATH"; {_facade.shlex.join(native_args)}'
            from .runtimes.base import wsl_argv
            args = [_facade.shutil.which("wsl") or "wsl", *wsl_argv(wsl_command)[1:]]
        else:
            raise RuntimeError("Hermes is not on this computer. Set it up in Settings, Connections.")
        env = for_program(env, "hermes", hermes_provider if "--provider" in native_args else "")
        display_command = self._display_command(args)
        workspace_path = _facade.Path(str(payload.get("workspacePath") or self.root)).expanduser()
        if not workspace_path.exists():
            workspace_path = self.root
        result, stdout, _stderr, elapsed_ms = _facade._run_process_capture(
            args,
            cwd=workspace_path,
            timeout=_facade._agent_chat_runtime_timeout_seconds(payload, route),
            extra_env=env,
        )
        reply = _facade._extract_model_reply(result)
        if not reply:
            raise RuntimeError("Hermes finished without a readable model reply.")
        now = _facade._utc_now()
        tool_timeline, files_changed, change_evidence_available = _facade._chat_runtime_evidence_from_process(
            result,
            stdout=stdout,
            now=now,
            elapsed_ms=elapsed_ms,
        )
        result_payload = {
            "reply": reply,
            "runtime": "hermes",
            "promptDelivery": {
                "channel": "system_overlay" if instructions else "runtime_default",
                "replacesBase": False,
                "sha256": _facade.hashlib.sha256(instructions.encode("utf-8")).hexdigest() if instructions else None,
            },
            "sessionId": _facade._safe_identifier(payload.get("sessionId") or "neyvia_chat"),
            "route": {
                **route,
                "provider": hermes_provider or route["provider"],
                "model": hermes_model,
                "model_id": f"{hermes_provider or route['provider']}/{hermes_model}" if hermes_model else hermes_provider or route["provider"],
            },
            "raw": result,
            "elapsedMs": elapsed_ms,
            "command": display_command,
            "toolTimeline": tool_timeline,
            "filesChanged": files_changed,
            "changeEvidenceAvailable": change_evidence_available,
        }
        self._record_runtime_route_proof(payload, result_payload, root=self.root)
        return result_payload


    def _run_opencode_chat(self, payload: dict[str, Any]) -> dict[str, Any]:
        _facade = _backend_facade()
        from .agent_prompt_library import compiled_role_prompt, has_authored_prompt, ROLES
        prompt_root = _facade.Path(str(payload.get("_profileWorkspacePath") or payload.get("workspacePath") or self.root))
        role = str(payload.get("agentRole") or "chat")
        role = role if role in ROLES else "chat"
        instructions = str(payload.get("_systemInstructions") or "")
        if not instructions and has_authored_prompt(prompt_root, role, **_facade._chat_prompt_scope(payload)):
            instructions = compiled_role_prompt(prompt_root, role, **_facade._chat_prompt_scope(payload))
        prompt = _facade._chat_prompt({**payload, "_roleInstructionsInSystem": True}) if instructions else _facade._chat_prompt(payload)
        env = self._provider_env()
        command = (_facade.shutil.which("opencode", path=env.get("PATH") or _facade.os.environ.get("PATH"))
                   or _facade.tool_discovery.which("opencode"))
        if not command:
            raise RuntimeError("OpenCode is not on this computer. Set it up in Settings, Connections.")
        route = self._chat_route(payload)
        raw_route = payload.get("route") if isinstance(payload.get("route"), dict) else {}
        if (
            str(raw_route.get("provider") or "").strip().lower() == "opencode"
            and "model" in raw_route
            and not str(raw_route.get("model") or "").strip()
        ):
            route = {**route, "model": "", "model_id": ""}
        workspace_path = _facade.Path(str(payload.get("workspacePath") or self.root)).expanduser()
        if not workspace_path.exists():
            workspace_path = self.root
        workspace_id = _facade._safe_identifier(payload.get("workspaceId") or workspace_path.name, "workspace")
        session_id = _facade._safe_identifier(payload.get("sessionId") or f"neyvia_chat_{workspace_id}", "neyvia_chat")
        args = [
            _facade.sys.executable,
            "-m",
            "grant_agent.opencode_bridge",
            "--opencode-command",
            command,
            "--mode",
            "mission" if payload.get("_allowMutation") else "chat",
            "--prompt-stdin",
            "--project-root",
            str(payload.get("_profileWorkspacePath") or ""),
        ]
        tools_binding = self._main_chat_tools(payload)
        if tools_binding is not None:
            from .warm_sessions import _prepared_agent_run
            args.extend(["--neyvia-mcp-root", _prepared_agent_run.get()[3], "--neyvia-mcp-session", _prepared_agent_run.get()[2]])
            env = {**env, "NEYVIA_UI_STATE_ROOT": str(self.root), "NEYVIA_PROOF_ROOT": str(self.root)}
        from .runtimes.base import opencode_data_home
        env["XDG_DATA_HOME"] = str(opencode_data_home())
        prompt = self._main_chat_packet(payload, "opencode", tools=tools_binding is not None)[0] + prompt
        if (turns := _facade._agent_chat_max_turns(payload)) is not None:  # the bridge reads no value as no limit
            args.extend(["--max-steps", str(turns)])
        if instructions:
            instruction_hash = _facade.hashlib.sha256(instructions.encode("utf-8")).hexdigest()
            from .project_privacy import private_folder
            instruction_path = private_folder(prompt_root / ".agent_control") / "neyvia_agent" / "instructions" / f"{instruction_hash}.txt"
            instruction_path.parent.mkdir(parents=True, exist_ok=True)
            if not instruction_path.exists():
                instruction_path.write_text(instructions, encoding="utf-8", newline="\n")
            args.extend(["--instructions-file", str(instruction_path)])
        if route.get("model_id"):
            args.extend(["--model", route["model_id"]])
        if session_id:
            args.extend(["--title", session_id[:80]])
        if payload.get("_allowMutation"):
            for directory in payload.get("_authorizedExternalDirectories") or []:
                args.extend(["--external-directory", str(directory)])
            if payload.get("_resumeExternalRuntimeSessionId"):
                args.extend(["--resume-session", str(payload["_resumeExternalRuntimeSessionId"])])
        variant = route.get("effort") or ""
        if str(raw_route.get("effort") or "").lower() == "default":
            variant = ""
            route = {**route, "effort": "default"}
        if variant in {"none", "minimal", "low", "medium", "high", "xhigh", "max", "thinking"}:
            args.extend(["--variant", variant])
        display_command = self._display_command(args)
        with tools_binding or nullcontext({}) as private_env:
            result, stdout, _stderr, elapsed_ms = _facade._run_process_capture(
                args,
                cwd=workspace_path,
                timeout=_facade._agent_chat_runtime_timeout_seconds(payload, route),
                extra_env={**env, **private_env},
                on_event=payload.get("_onRuntimeEvent"),
                stdin_text=prompt,
            )
        reply = _facade._extract_model_reply(result)
        if not reply:
            reply = _facade._extract_fluxio_event_reply(stdout)
        if not reply:
            raise RuntimeError("OpenCode finished without a readable model reply.")
        now = _facade._utc_now()
        tool_timeline, files_changed, change_evidence_available = _facade._chat_runtime_evidence_from_process(
            result,
            stdout=stdout,
            now=now,
            elapsed_ms=elapsed_ms,
        )
        events = _facade._parse_json_objects_from_text(stdout)
        external_session = next((event.get("data", {}).get("externalRuntimeSessionId")
                                 for event in reversed(events)
                                 if event.get("data", {}).get("externalRuntimeSessionId")), None)
        return {
            "reply": reply,
            "runtime": "opencode",
            "sessionId": session_id,
            "externalRuntimeSessionId": external_session,
            "route": route,
            "raw": result,
            "elapsedMs": elapsed_ms,
            "command": display_command,
            "toolTimeline": tool_timeline,
            "filesChanged": files_changed,
            "changeEvidenceAvailable": change_evidence_available,
        }


    def _run_managed_cli_chat(
        self,
        payload: dict[str, Any],
        *,
        runtime_id: str,
    ) -> dict[str, Any]:
        _facade = _backend_facade()
        spec = _facade.MANAGED_CLI_SPECS[runtime_id]
        prompt = ""
        system_prompt_file = ""
        instructions = ""
        profile_id = str(
            payload.get("harnessProfileId") or payload.get("harness_profile_id") or ""
        ).strip()
        profile_workspace = _facade.Path(
            str(payload.get("_profileWorkspacePath") or payload.get("workspacePath") or self.root)
        ).expanduser()
        env = _facade.runtime_subprocess_env(profile_workspace)
        if runtime_id != "antigravity":
            env.update(self._provider_env())
            env.update(_facade.harness_gateway_environment(profile_workspace, runtime_id, profile_id, env))
        env["PYTHONPATH"] = _backend_pythonpath(env)
        command = _facade.shutil.which(
            spec.command_name,
            path=env.get("PATH") or _facade.os.environ.get("PATH"),
        )
        if not command:
            raise RuntimeError(
                f"{spec.label} is not on this computer. Set it up in Settings, Connections."
            )
        raw_route = payload.get("route") if isinstance(payload.get("route"), dict) else {}
        try:
            configured_default = "model" in raw_route and not str(raw_route.get("model") or "").strip() and not env.get("FLUXIO_HARNESS_MODEL")
            model = "" if configured_default else _facade.normalize_managed_cli_model(
                runtime_id,
                str(
                    raw_route.get("model")
                    or payload.get("model")
                    or env.get("FLUXIO_HARNESS_MODEL")
                    or ""
                ),
                allow_custom=bool(profile_id)
                or runtime_id
                in {
                    "grok-build",
                    "prime-agent",
                    "pi",
                    "gptme",
                    "deepseek-harness",
                    "wallbreaker",
                    "rook",
                },
            )
        except ValueError as exc:
            raise RuntimeError(str(exc)) from exc
        effort = str(raw_route.get("effort") or payload.get("effort") or "high").strip().lower()
        role = str(raw_route.get("role") or payload.get("role") or "executor").strip().lower()
        operation_mode = (
            "mission"
            # 21 Nov, Paul: a chat the person allowed to change files may do so in any role (a full-access planner
            # was told "do not modify files"). Security-only runtimes still require the executor role below.
            if bool(payload.get("_allowMutation"))
            else "chat"
        )
        if spec.security_only:
            if role != "executor" or operation_mode != "mission":
                raise RuntimeError(
                    f"{spec.label} can run only as the executor of an orchestration."
                )
            if payload.get("authorizedSecurity") is not True:
                raise RuntimeError(
                    f"{spec.label} requires an explicit authorized-security acknowledgement."
                )
        route = {
            "provider": runtime_id,
            "model": model,
            "model_id": model,
            "effort": "default" if runtime_id == "antigravity" else (effort if effort and effort != "default" else "high"),
            "role": role,
            "transport": spec.headless_transport,
            "harnessProfileId": profile_id,
            "authPreference": (
                "google-subscription" if runtime_id == "antigravity" else "authorized-security-profiles"
                if spec.security_only
                else "api-key-or-provider-login"
            ),
            "operationMode": operation_mode,
        }
        if runtime_id == "claude-code":
            from .agent_prompt_library import compiled_role_prompt, has_authored_prompt, ROLES
            prompt_root = profile_workspace
            prompt_role = str(
                payload.get("agentRole")
                or payload.get("_promptRole")
                or raw_route.get("promptRole")
                or "chat"
            ).strip().lower()
            prompt_role = prompt_role if prompt_role in ROLES else "chat"
            prompt_scope = {
                "runtime": runtime_id,
                "provider": str(raw_route.get("provider") or payload.get("provider") or runtime_id),
                "model": model,
            }
            instructions = str(payload.get("_systemInstructions") or "")
            if not instructions and has_authored_prompt(prompt_root, prompt_role, **prompt_scope):
                instructions = compiled_role_prompt(prompt_root, prompt_role, **prompt_scope)
            if instructions:
                prompt_hash = _facade.hashlib.sha256(instructions.encode("utf-8")).hexdigest()
                from .project_privacy import private_folder
                instruction_path = private_folder(prompt_root / ".agent_control") / "neyvia_agent" / "instructions" / f"{prompt_hash}.txt"
                instruction_path.parent.mkdir(parents=True, exist_ok=True)
                if not instruction_path.exists():
                    instruction_path.write_text(instructions, encoding="utf-8", newline="\n")
                system_prompt_file = str(instruction_path)
                prompt = _facade._chat_prompt({
                    **payload,
                    "agentRole": prompt_role,
                    "_systemInstructions": instructions,
                    "_roleInstructionsInSystem": True,
                })
        if not prompt:
            prompt = _facade._chat_prompt(payload)
        runtime_timeout_seconds = _facade._agent_chat_runtime_timeout_seconds(payload, route)
        workspace_path = _facade.Path(str(payload.get("workspacePath") or self.root)).expanduser()
        if not workspace_path.exists():
            workspace_path = self.root
        workspace_id = _facade._safe_identifier(
            payload.get("workspaceId") or workspace_path.name,
            "workspace",
        )
        logical_session_id = _facade._safe_identifier(
            payload.get("sessionId") or f"neyvia_chat_{workspace_id}",
            "neyvia_chat",
        )
        with self.conversation_store._connection() as connection:
            prior = connection.execute(
                "SELECT json_extract(metadata_json, '$.runtimeResult.externalRuntimeSessionId'), "
                "json_extract(metadata_json, '$.runtimeResult.nativeSessionWorkspace') "
                "FROM conversation_turns WHERE conversation_id = ? "
                "AND json_extract(metadata_json, '$.runtimeResult.runtime') = ? "
                "AND json_extract(metadata_json, '$.runtimeResult.externalRuntimeSessionId') IS NOT NULL "
                "ORDER BY created_at DESC, turn_id DESC LIMIT 1", (logical_session_id, runtime_id)).fetchone()
        # These protocols can continue without binding the session to a prior
        # disposable execution directory. Others receive Neyvia's saved history
        # in a fresh native turn: never resume them against a different cwd.
        from .harness_acp import RUNTIMES as acp_runtimes
        resumable = runtime_id in {"claude-code", "gptme"} or runtime_id in acp_runtimes
        if runtime_id in acp_runtimes and env.get("NEYVIA_UI_BACKEND_URL"):
            resumable = bool(prior and prior[1] == "retained-acp-v1")
        external_session_id = str(prior[0] or "") if prior and resumable else ""
        resume_session = bool(external_session_id)
        route["nativeContinuity"] = "resume-requested" if resume_session else "saved-history-in-prompt" if prior else "new-session"
        if not external_session_id and runtime_id in {"claude-code", "grok-build", "gptme"}:
            external_session_id = str(
                _facade.uuid.uuid5(_facade.uuid.NAMESPACE_URL, f"fluxio:{runtime_id}:chat:{logical_session_id}")
            )
            # 21 Nov: a turn that failed (turn limit, crash) never saved its session id, so every later turn sent
            # --session-id for a Claude session that already existed and Claude refused it in a second. Resume it.
            if runtime_id == "claude-code" and claude_session_exists(external_session_id, env):
                resume_session = True
                route["nativeContinuity"] = "resume-requested"
        from .warm_sessions import _prepared_agent_run, launch_agent_binding
        prepared = _prepared_agent_run.get()
        tools_binding = self._main_chat_tools(payload) if runtime_id == "claude-code" else None
        if tools_binding is None and (prepared and env.get("NEYVIA_UI_BACKEND_URL") and operation_mode == "chat"
                                      and runtime_id in acp_runtimes | {"kimi-code", "pi", "deepseek-harness", "gptme"}):
            from uuid import uuid4
            channel = self.root / ".agent_control" / "cli-tool-bindings" / (uuid4().hex + ".binding")
            tools_binding = launch_agent_binding(self.root, workspace_path, channel,
                permission_mode="read-only", native_mutation_tools=(), role="chat")
        # A session the program goes on with holds what it was told before; every other start is told everything.
        others, told = self._main_chat_packet(payload, runtime_id, remembers=resume_session, tools=tools_binding is not None)
        prompt = others + prompt
        handed = _facade.tool_discovery.prompt_file_args(self.root, prompt) or ["--prompt", prompt]
        args = [
            _facade.sys.executable,
            "-P",
            "-m",
            "grant_agent.external_cli_bridge",
            "--runtime",
            runtime_id,
            "--command",
            command,
            *handed,
            "--mode",
            operation_mode,
            "--permission-mode",
            str(payload.get("_permissionMode") or "read-only"),
            "--session-id",
            external_session_id,
            "--workspace-root",
            str(workspace_path),
            "--project-root",
            str(payload.get("_profileWorkspacePath") or workspace_path),
        ]
        if resume_session:
            args.append("--resume-session")
        if model:
            args.extend(["--model", model])
        if route["effort"]:
            args.extend(["--effort", route["effort"]])
        if profile_id:
            args.extend(["--harness-profile", profile_id])
        if system_prompt_file:
            args.extend(["--system-prompt-file", system_prompt_file])
        if tools_binding is not None:
            env.update(NEYVIA_UI_STATE_ROOT=str(self.root), NEYVIA_PROOF_ROOT=str(self.root))
            args.extend(["--neyvia-mcp-root", prepared[3], "--neyvia-mcp-session", prepared[2]])
        display_args = list(args)
        prompt_index = display_args.index(handed[0])
        display_args[prompt_index:prompt_index + len(handed)] = ["--prompt", "<prompt>"]
        display_command = self._display_command(display_args)
        with tools_binding or nullcontext({}) as private_env:
            result, stdout, _stderr, elapsed_ms = _facade._run_process_capture(
                args, cwd=workspace_path, timeout=runtime_timeout_seconds,
                extra_env={**env, **private_env}, on_event=payload.get("_onRuntimeEvent"))
        reply = _facade._extract_model_reply(result) or _facade._extract_fluxio_event_reply(stdout)
        if not reply:
            raise RuntimeError(f"{spec.label} finished without a readable model reply.")
        told()
        now = _facade._utc_now()
        tool_timeline, files_changed, change_evidence_available = _facade._chat_runtime_evidence_from_process(
            result,
            stdout=stdout,
            now=now,
            elapsed_ms=elapsed_ms,
        )
        events = _facade._parse_json_objects_from_text(stdout)
        observed_session = next((event.get("data", {}).get("externalRuntimeSessionId")
                                 for event in reversed(events)
                                 if event.get("data", {}).get("externalRuntimeSessionId")), "")
        native_workspace = next((event.get("data", {}).get("nativeSessionWorkspace")
                                 for event in reversed(events)
                                 if event.get("data", {}).get("nativeSessionWorkspace")), "")
        result_payload = {
            "reply": reply,
            "runtime": runtime_id,
            "sessionId": logical_session_id,
            "externalRuntimeSessionId": observed_session,
            "nativeSessionWorkspace": native_workspace,
            "route": route,
            "raw": result,
            "elapsedMs": elapsed_ms,
            "runtimeTimeoutSeconds": runtime_timeout_seconds,
            "command": display_command,
            "toolTimeline": tool_timeline,
            "filesChanged": files_changed,
            "changeEvidenceAvailable": change_evidence_available,
        }
        self._record_runtime_route_proof(payload, result_payload, root=self.root)
        return result_payload


    def _run_cursor_chat(self, payload: dict[str, Any]) -> dict[str, Any]:
        _facade = _backend_facade()
        prompt = self._main_chat_packet(payload, "cursor")[0] + _facade._chat_prompt(payload)
        env = for_program(self._provider_env(), "cursor")  # Cursor signs in by itself
        command = (
            _facade.shutil.which("cursor-agent", path=env.get("PATH") or _facade.os.environ.get("PATH"))
            or _facade.shutil.which("cursor", path=env.get("PATH") or _facade.os.environ.get("PATH"))
        )
        if not command:
            raise RuntimeError("Cursor is not on this computer. Set it up in Settings, Connections.")
        route = self._chat_route(payload)
        workspace_path = _facade.Path(str(payload.get("workspacePath") or self.root)).expanduser()
        from .project_programs import refusal
        # A turn that only reads works in a new copy of the project each time: the question and its answer belong to the project.
        if why := refusal(self.root, "cursor", payload.get("_profileWorkspacePath") or workspace_path, str(payload.get("sessionId") or "")):
            raise RuntimeError(why)
        args = [command, "agent", "--print", "--output-format", "json"]
        if route.get("model"):
            args.extend(["--model", route["model"]])
        if bool(payload.get("_allowMutation")):
            args.append("--force")
        else:
            args.extend(["--mode", "ask"])
        args.append(_facade.tool_discovery.prompt_text(workspace_path, prompt))
        from .external_cli_bridge import _popen_args
        try:
            result, stdout, _stderr, elapsed_ms = _facade._run_process_capture(
                _popen_args(args),  # on Windows cmd.exe would read the launcher's prompt again and stop at its first line
                cwd=workspace_path,
                timeout=_facade._agent_chat_runtime_timeout_seconds(payload, self._chat_route(payload)),
                extra_env=env,
            )
        except RuntimeError as failure:
            if _facade.re.search(r"--trust\b|workspace trust", str(failure), _facade.re.I):
                # Trusting a folder lets Cursor start what the folder names: that stays the person's own answer to Cursor.
                failure.args = ("Cursor does not trust this folder yet. Open Terminal in Neyvia, go to the folder, run cursor-agent "
                                "and choose to trust it. Then send your message again.",)
            raise
        reply = _facade._extract_model_reply(result) or _facade._extract_fluxio_event_reply(stdout)
        if not reply:
            raise RuntimeError("Cursor Agent finished without a readable model reply.")
        tool_timeline, files_changed, change_evidence_available = _facade._chat_runtime_evidence_from_process(
            result,
            stdout=stdout,
            now=_facade._utc_now(),
            elapsed_ms=elapsed_ms,
        )
        return {
            "reply": reply,
            "runtime": "cursor",
            "sessionId": _facade._safe_identifier(payload.get("sessionId") or "neyvia_chat"),
            "route": {**route, "provider": "cursor"},
            "raw": result,
            "elapsedMs": elapsed_ms,
            "command": self._display_command(args[:-1] + ["<prompt>"]),
            "toolTimeline": tool_timeline,
            "filesChanged": files_changed,
            "changeEvidenceAvailable": change_evidence_available,
        }


    def _image_playground_readiness(self) -> dict[str, Any]:
        _facade = _backend_facade()
        env = self._provider_env()
        has_openai_api_key = bool(
            str(env.get("OPENAI_API_KEY") or "").strip()
            or str(self.provider_secrets.get("openai") or "").strip()
        )
        fluxio_gpt_image_command = str(
            env.get("FLUXIO_GPT_IMAGE2_COMMAND")
            or _facade.os.environ.get("FLUXIO_GPT_IMAGE2_COMMAND")
            or ""
        ).strip()
        codex_auth = _facade._openai_codex_oauth_status(
            session_secrets=self.provider_secrets
        )
        from .neyvia_image_generate import codex_cli_status, list_jobs, sweep_stale_jobs

        codex_cli = codex_cli_status(env)
        sweep_stale_jobs(self.root)
        provider_route_ready = bool(codex_cli.get("ready"))
        return {
            "schema": "fluxio.image_playground_readiness.v1",
            "providerId": _facade.IMAGE_PROVIDER_CODEX_SUBSCRIPTION_ID,
            "model": _facade.IMAGE_PROVIDER_CODEX_EXPECTED_MODEL,
            "legacyCommandModel": "gpt-image-1",
            "hasOpenAiApiKey": has_openai_api_key,
            "hasFluxioGptImageCommand": bool(fluxio_gpt_image_command),
            "providerRouteReady": provider_route_ready,
            "codexSubscriptionReady": bool(codex_cli.get("ready")),
            "codexCli": {k: v for k, v in codex_cli.items() if k != "path"},
            "recentJobs": list_jobs(self.root, 5),
            "authSource": codex_auth.get("source"),
        }


    @staticmethod
    def _agent_chat_persistence_ids(
        payload: dict[str, Any],
    ) -> tuple[str, str, str] | None:
        _facade = _backend_facade()
        raw = (
            str(
                payload.get("conversationId")
                or payload.get("conversation_id")
                or ""
            ).strip(),
            str(
                payload.get("userTurnId")
                or payload.get("user_turn_id")
                or ""
            ).strip(),
            str(
                payload.get("assistantTurnId")
                or payload.get("assistant_turn_id")
                or ""
            ).strip(),
        )
        if not all(raw):
            return None
        normalized = tuple(_facade._safe_identifier(value, "") for value in raw)
        if normalized != raw:
            raise RuntimeError(
                "Conversation and turn IDs must use letters, digits, dot, "
                "underscore, or hyphen and be at most 80 characters."
            )
        return normalized


    def _agent_chat_replay(
        self,
        ids: tuple[str, str, str],
    ) -> dict[str, Any] | None:
        _facade = _backend_facade()
        conversation_id, _, assistant_turn_id = ids
        try:
            turn = self.conversation_store.get_turn(assistant_turn_id)
        except KeyError:
            return None
        if turn.get("conversationId") != conversation_id:
            raise RuntimeError(
                f"conversation turn id conflict: {assistant_turn_id}"
            )
        metadata = turn.get("metadata")
        runtime_result = (
            metadata.get("runtimeResult")
            if isinstance(metadata, dict)
            else None
        )
        if not isinstance(runtime_result, dict):
            raise RuntimeError(
                "Persisted assistant turn is missing replay metadata"
            )
        replay = _facade.copy.deepcopy(runtime_result)
        replay["conversationPersistence"] = {
            "status": "replayed",
            "conversationId": conversation_id,
            "turnId": assistant_turn_id,
            "storage": "sqlite",
        }
        return replay


    def _begin_agent_chat_persistence(
        self,
        payload: dict[str, Any],
    ) -> tuple[tuple[str, str, str] | None, dict[str, Any] | None]:
        _facade = _backend_facade()
        ids = self._agent_chat_persistence_ids(payload)
        if ids is None:
            return None, None
        key = ids[2]
        while True:
            with self._agent_chat_persistence_lock:
                condition = self._agent_chat_persistence_inflight.get(key)
                if condition is not None:
                    condition.wait(timeout=1.0)
                    continue
                condition = _facade.threading.Condition(self._agent_chat_persistence_lock)
                self._agent_chat_persistence_inflight[key] = condition
            # Only the matching request waits for this reservation. SQLite reads/writes and
            # semantic projection must not hold the lock needed by other chats' finish paths.
            try:
                replay = self._agent_chat_replay(ids)
                if replay is not None:
                    self._finish_agent_chat_persistence(ids)
                    return None, replay
                self._ensure_agent_chat_user_turn(payload, ids)
                return ids, None
            except BaseException:
                self._finish_agent_chat_persistence(ids)
                raise


    def _ensure_agent_chat_user_turn(
        self,
        payload: dict[str, Any],
        ids: tuple[str, str, str],
    ) -> None:
        conversation_id, user_turn_id, _ = ids
        from .memory_recall import visible_chat_text
        # The saved turn (and the automatic title made from it) is what the person typed; a recall packet the
        # broker put in front of it is for the model only.
        message = visible_chat_text(str(payload.get("message") or "")).strip()
        if not message:
            raise RuntimeError("Chat message is required.")
        try:
            self.conversation_store.get_conversation(conversation_id, include_semantic=False)
        except KeyError:
            self.conversation_store.create_conversation(
                workspace_id=str(
                    payload.get("workspaceId")
                    or payload.get("workspace_id")
                    or ""
                ),
                kind="chat",
                title=message,
                metadata={
                    "source": "agent-chat-runtime",
                    "sessionId": str(payload.get("sessionId") or ""),
                    "goalMode": payload.get("goalMode") is True,
                    "workspacePath": str(payload.get("workspacePath") or self.root),
                },
                conversation_id=conversation_id,
                now=str(payload.get("requestStartedAt") or "") or None,
            )
        if isinstance(payload.get("goalMode"), bool):
            existing = self.conversation_store.get_conversation(conversation_id, include_semantic=False)
            if (existing.get("metadata") or {}).get("goalMode", False) != payload["goalMode"]:
                self.conversation_store.set_goal_mode(conversation_id, payload["goalMode"])
        self.conversation_store.append_turn(
            conversation_id,
            role="user",
            content=message,
            source="operator-submitted",
            metadata={
                "runtime": str(
                    payload.get("runtime")
                    or payload.get("runtimeId")
                    or "codex"
                ),
                "requestStartedAt": str(
                    payload.get("requestStartedAt") or ""
                ),
                "attachments": [
                    {
                        "name": item["name"],
                        "mime": item["mime"],
                        "size": item["size"],
                        "sha256": item["sha256"],
                    }
                    for item in payload.get("_validatedChatAttachments") or []
                ],
            },
            turn_id=user_turn_id,
            idempotent=True,
            now=str(payload.get("requestStartedAt") or "") or None,
        )


    @staticmethod
    def _compact_agent_chat_result(
        result: dict[str, Any],
    ) -> dict[str, Any]:
        _facade = _backend_facade()
        allowed = (
            "reply",
            "runtime",
            "sessionId",
            "externalRuntimeSessionId",
            "nativeSessionWorkspace",
            "accessNote",
            "route",
            "status",
            "error",
            "elapsedMs",
            "command",
            "toolTimeline",
            "filesChanged",
            "changeEvidenceAvailable",
            "readOnly",
            "compartment",
            "pendingQuestions",
            "promptHash",
            "goalLoop",
            "messageKind",
            "proof", "turnCompletion",
            "steeredMessages",
            "options", "optionsGate", "turnReceipt",
            "recovery", "receiptPath", "transportTiming", "externalRuntimeSessionId", "processStopped", "cancelledByUser", "processId", "startedAt", "endedAt",
        )
        return {
            key: _facade.copy.deepcopy(result[key])
            for key in allowed
            if key in result
        }


    def _persist_agent_chat_result(
        self,
        payload: dict[str, Any],
        ids: tuple[str, str, str],
        result: dict[str, Any],
    ) -> dict[str, Any]:
        conversation_id, _, assistant_turn_id = ids
        exact_paste = (result.get("exactPastedReply") is True and result.get("runtime") == "neyvia-agent"
                       and result.get("status") == "completed")
        reply = str(result.get("reply") or "")
        if not exact_paste or not reply.strip():
            reply = reply.strip()
        visible_content = reply or str(
            result.get("error") or "Runtime failed without a readable reply."
        )
        source = (
            "backend-runtime-reply"
            if reply
            else "backend-runtime-error"
        )
        try:
            existing = self.conversation_store.get_turn(assistant_turn_id, hydrate=False)
        except KeyError:
            existing = None
        if existing is not None and ((existing.get("metadata") or {}).get("runtimeResult") or {}).get("recoveredFromStream"):
            # The service already declared this worker gone and kept its streamed answer; a call that wakes later
            # never writes a second reply over it.
            result["conversationPersistence"] = {"status": "already-recovered", "conversationId": conversation_id,
                                                 "turnId": assistant_turn_id, "storage": "sqlite"}
            return result
        kept_fields = self._kept_answer_fields(assistant_turn_id, result, reply)
        if kept_fields.get("content"):
            visible_content = kept_fields.pop("content")
            source = "backend-runtime-reply"
            if "keptAnswer" not in kept_fields:
                result["reply"] = visible_content  # a reconnecting window reads the same reply the chat saved
        compact = self._compact_agent_chat_result(result)
        compact.update(kept_fields)
        if isinstance(compact.get("compartment"), dict):
            # Store the turn's own messages and a reference, not the session window.
            compact["compartment"] = self.conversation_store.compartment_for_storage(
                conversation_id,
                compact["compartment"],
            )
        self.conversation_store.append_turn(
            conversation_id,
            role="assistant",
            content=visible_content,
            source=source,
            **({"exact_pasted_reply": True} if exact_paste and visible_content == reply else {}),
            metadata={
                # The mode this turn ran with (the runners default to read-only).
                "runtimeResult": {**compact, "permissionMode": str(payload.get("_permissionMode") or "read-only")},
                "requestStartedAt": str(
                    payload.get("requestStartedAt") or ""
                ),
            },
            turn_id=assistant_turn_id,
            idempotent=True,
        )
        result["conversationPersistence"] = {
            "status": "persisted",
            "conversationId": conversation_id,
            "turnId": assistant_turn_id,
            "storage": "sqlite",
        }
        return result


    def _kept_answer_fields(self, assistant_turn_id: str, result: dict[str, Any], reply: str) -> dict[str, Any]:
        """The saved reply never loses an answer the model already streamed (plans/41/keep-replies.md).

        A finished turn that ran more than one round (goal loop, CL or turn-loop send-back, steering) keeps each
        earlier answer in front of the final one; a turn that failed, timed out or was stopped keeps every answer
        it streamed, with one plain line under it. Read from the turn's own stream, so every runtime that writes
        one (Native, the Codex-backed route) behaves the same."""
        from .chat_message_events import stopped_reply, with_mid_reports
        from .chat_stream import stream_turn_record
        try:
            parts = stream_turn_record(self.root, assistant_turn_id)["parts"]
        except (OSError, ValueError):
            parts = []
        if not parts:
            return {}
        status = str(result.get("status") or "").lower()
        if status in {"failed", "error", "timeout", "cancelled", "canceled", "stop_unconfirmed", "interrupted"}:
            reason = str(result.get("error") or "") or (reply if reply and reply not in parts else "")
            if status in {"failed", "error", "timeout"}:
                from .failure_words import chat_failure
                reason = chat_failure(reason)
            kept, line = stopped_reply(parts, reason or "it ended without a result.")
            if not kept:
                return {}
            return {"content": kept + "\n\n" + line, "keptAnswer": kept, "stopLine": line, "answerParts": parts}
        composed = with_mid_reports(parts, reply)
        if composed == reply:
            return {}
        return {"content": composed, "answerParts": parts}


    def _finish_agent_chat_persistence(
        self,
        ids: tuple[str, str, str],
    ) -> None:
        key = ids[2]
        with self._agent_chat_persistence_lock:
            condition = self._agent_chat_persistence_inflight.pop(key, None)
            if condition is not None:
                condition.notify_all()


    def _resolve_chat_runtime_delegation(
        self,
        payload: dict[str, Any],
        runtime: str,
    ) -> dict[str, Any] | None:
        """Verify a claimed ecosystem override against the durable registry.

        The client states which runtime it believes owns the conversation loop.
        That claim is only echoed back as a receipt when a matching open
        invocation actually exists, so a delegation shown in the UI always
        corresponds to a recorded one.
        """

        claim = payload.get("runtimeDelegation") or payload.get("runtime_delegation")
        if not isinstance(claim, dict):
            return None
        invocation_id = str(claim.get("invocationId") or claim.get("invocation_id") or "").strip()
        responsibility = str(claim.get("responsibility") or "").strip()
        if not invocation_id or not responsibility:
            return None
        try:
            from . import neyvia_runtime_invocation as runtime_invocation

            registry = runtime_invocation.load_registry(self.root)
        except Exception:  # pragma: no cover - depends on local workspace state
            return None
        record = next(
            (
                item
                for item in registry.get("invocations") or []
                if item.get("invocationId") == invocation_id
            ),
            None,
        )
        if record is None or responsibility not in (record.get("delegated") or []):
            return {
                "verified": False,
                "responsibility": responsibility,
                "claimedRuntime": str(claim.get("runtime") or ""),
                "detail": "No open invocation delegates this responsibility. The turn ran on the Neyvia route.",
            }
        return {
            "verified": True,
            "responsibility": responsibility,
            "runtime": record.get("runtime"),
            "mode": record.get("mode"),
            "invocationId": invocation_id,
            "effectiveRuntime": runtime,
            "retained": record.get("retained") or [],
            "detail": (
                f"Neyvia remains the ecosystem; {record.get('runtime')} powered "
                f"{responsibility} for this turn."
            ),
        }


    @staticmethod
    def _typed_turn() -> bool:
        """Whether the person wrote this turn's message: not a program with their sign-in, another chat or Neyvia."""
        from .connected_sessions.authors import TURN_AUTHOR, TURN_WORDS
        from .local_caller import ASKED_BY_PERSON
        return ASKED_BY_PERSON.get() is not False and TURN_AUTHOR.get() == "person" and TURN_WORDS.get() != ""

    def _begin_task_loop(self, payload: dict[str, Any]) -> dict[str, Any]:
        """A turn starts: what a message the person typed says about the previous answer is learned, and the note for this
        kind of task comes back. Learning is a help: when it cannot run, the turn goes on without it."""
        try:
            from .connected_sessions.authors import TURN_WORDS
            from .task_loop import TaskLoop
            route = self._chat_route(payload)
            chat = str(payload.get("conversationId") or payload.get("sessionId") or "")
            return TaskLoop(self.root).begin(
                source="neyvia-chat", session="neyvia-chat:" + chat if chat else "", text=TURN_WORDS.get() or str(payload.get("message") or ""),
                human=WebBackendChatMixin._typed_turn(), provider=str(route.get("provider") or ""),
                runtime=str(payload.get("runtime") or payload.get("runtimeId") or "codex"), model=str(route.get("model") or ""),
                effort=str(route.get("effort") or ""))
        except Exception:  # noqa: BLE001 - see above
            return {}

    def _finish_task_loop(self, loop_run: dict[str, Any], result: dict[str, Any], seconds: float) -> None:
        """The turn's end is recorded: its status, answer, time and the tokens its program reported."""
        try:
            from .task_loop import TaskLoop
            raw = result.get("raw") if isinstance(result.get("raw"), dict) else {}
            usage = next((row for row in (result.get("usage"), raw.get("usage")) if isinstance(row, dict)), None)
            TaskLoop(self.root).finish(
                loop_run["runId"], status=str(result.get("status") or "completed"), answer=str(result.get("reply") or ""),
                model=str((result.get("route") or {}).get("model") or ""), provider=str((result.get("route") or {}).get("provider") or ""), runtime=str(result.get("runtime") or ""), usage=usage,
                seconds=seconds, edits=len(result.get("filesChanged") or []))
        except Exception:  # noqa: BLE001 - the answer is already there; a missing learning record never takes it away
            pass

    def _run_agent_chat(
        self,
        payload: dict[str, Any],
        *,
        allow_mutation: bool | None = None,
    ) -> dict[str, Any]:
        # Resolve defaults before looking up saved instructions, so the prompt
        # key is the route that actually executes, including on resumed chats.
        _facade = _backend_facade()
        from .warm_sessions import chat_startup_phases
        chat_started = _facade.time.perf_counter()
        mark_startup = chat_startup_phases(self.root, str(payload.get("assistantTurnId") or ""))
        mark_startup("chat.enter")
        from .chat_context import whole_text
        payload = {**whole_text(payload), "_promptRoute": self._chat_route(payload)}
        mark_startup("chat.route")
        if "goalMode" not in payload:
            conversation_id = str(payload.get("conversationId") or payload.get("sessionId") or "")
            try:
                saved = self.conversation_store.get_conversation(conversation_id)
                payload["goalMode"] = (saved.get("metadata") or {}).get("goalMode") is True
            except KeyError:
                payload["goalMode"] = False
        mutation_allowed = (
            bool(payload.get("_allowMutation"))
            if allow_mutation is None
            else bool(allow_mutation)
        )
        source_workspace = _facade.Path(
            str(payload.get("workspacePath") or self.root)
        ).expanduser().resolve()
        if not mutation_allowed:
            runtime_id = str(payload.get("runtime") or payload.get("runtimeId") or "").strip().lower()
            route_provider = str((payload.get("route") or {}).get("provider") or "").strip().lower()
            # The Codex app-server enforces read-only access itself. Copying an
            # entire source checkout before every short chat adds seconds to
            # first feedback; keep the mirror for every other runtime/transport.
            codex_read_only = (
                runtime_id in {"neyvia-agent", "neyvia", "own"}
                and route_provider == "openai-codex"
                and not (payload.get("harnessProfileId") or payload.get("harness_profile_id"))
                and not self._provider_env().get("OPENAI_API_KEY")
                and bool(_facade._resolve_codex_cli())
                and source_workspace.is_dir()
            )
            if codex_read_only:
                result = self._run_agent_chat(payload, allow_mutation=True)
                result["readOnly"] = {
                    "enforced": True,
                    "sourceWorkspace": str(source_workspace),
                    "executionWorkspace": str(source_workspace),
                    "mechanism": "codex-app-server-read-only",
                }
                return result
            # The restricted Windows runtime must be able to use the mirror as
            # its process working directory. Keep disposable state under the
            # already-authorized source ACL; .agent_control is excluded from
            # the mirror itself, so this cannot recurse.
            state_root = (
                source_workspace
                if _facade.os.name == "nt"
                else _facade._read_only_chat_state_root(self.root)
            )
            with _facade.isolated_read_only_workspace(
                source_workspace,
                state_root=state_root,
                include_paths=payload.get("readOnlyIncludePaths"),
            ) as mirror:
                isolated_payload = {
                    **payload,
                    "workspacePath": str(mirror),
                    "_profileWorkspacePath": str(source_workspace),
                    "_allowMutation": False,
                }
                result = self._run_agent_chat(
                    isolated_payload,
                    allow_mutation=True,
                )
                result["readOnly"] = {
                    "enforced": True,
                    "sourceWorkspace": str(source_workspace),
                    "executionWorkspace": str(mirror),
                }
                return result
        from .project_privacy import close_project
        close_project(source_workspace)
        persistence_ids, replay = self._begin_agent_chat_persistence(
            payload
        )
        mark_startup("chat.persistence")
        if replay is not None:
            return replay
        # All chat harnesses receive the same canonical task decisions. Native
        # renders this in its system instructions; external harnesses receive
        # it through _chat_prompt. Never trust a caller-supplied prompt fragment.
        from .collaboration_prompt import collaboration_instructions
        canonical_id = str(payload.get("parentSessionId") or payload.get("conversationId") or payload.get("sessionId") or "")
        try:
            self.conversation_store.get_conversation(canonical_id)
        except KeyError:
            canonical_id = ""
        payload = {**payload, "_collaborationInstructions": collaboration_instructions(
            self.root, canonical_id, question_root=self.root,
            session_id=str(payload.get("sessionId") or canonical_id), conversation_id=canonical_id,
            task_query=str(payload.get("message") or ""),
        ) if canonical_id else ""}
        mark_startup("chat.collaboration")
        staged_context = ""
        staged_files = []
        attachment_stage = _facade._staged_chat_attachments(
            _facade.Path(str(payload.get("workspacePath") or self.root)).expanduser().resolve(),
            payload.get("_validatedChatAttachments") if isinstance(payload.get("_validatedChatAttachments"), list) else [],
            manifest=staged_files,
        )
        try:
            staged_context = attachment_stage.__enter__()
            mark_startup("chat.attachments")
        except Exception:
            if persistence_ids is not None:
                self._finish_agent_chat_persistence(persistence_ids)
            raise
        payload = {**payload, "_chatAttachmentContext": staged_context, "_chatStagedFiles": staged_files}
        loop_run = self._begin_task_loop(payload) if payload.pop("_taskLoop", False) is True else {}
        if loop_run.get("note"):
            payload["_taskLoopNote"] = loop_run["note"]
        storage_payload = {
            key: value for key, value in payload.items()
            if key not in {"attachments", "_validatedChatAttachments", "_chatAttachmentContext", "_chatStagedFiles", "_taskLoopNote"}
        }
        runtime = str(payload.get("runtime") or payload.get("runtimeId") or "codex").strip().lower()
        runtime_started = _facade.time.perf_counter()
        runtime_started_at = _facade._utc_now()
        stream_turn = str(payload.get("assistantTurnId") or "")
        if stream_turn:
            from .chat_stream import append_chat_stream
            payload = {**payload, "_onRuntimeEvent": lambda event: append_chat_stream(self.root, stream_turn, event)}
        cancellation_exc = None
        try:
            try:
                from .hermes_subscription_route import PROVIDER as subscription_provider
                if self._chat_route(payload).get("provider") == subscription_provider:
                    payload = {**payload, "exactRoute": True, "allowRuntimeFallback": False}
                    if runtime != "hermes":
                        raise RuntimeError("The Claude subscription plugin requires the Hermes runtime. No alternate runtime was started.")
                if runtime == "hermes":
                    result = self._run_hermes_chat(payload)
                elif runtime in {"neyvia-agent", "neyvia", "own"}:
                    result = self._run_neyvia_chat(payload)
                    # The child process timer starts *after* loading local Q6.
                    # Persist the enclosing chat time so a cold start counts,
                    # including on earlier turns after a history reload.
                    actual = result.get("route") or {}
                    if actual.get("provider") == "local":
                        from . import neyvia_metal
                        if neyvia_metal.enabled() and actual.get("model") == neyvia_metal.MODEL:
                            result["elapsedMs"] = round((_facade.time.perf_counter() - chat_started) * 1000)
                elif runtime in {"openclaw", "openclaw-local"}:
                    result = self._run_openclaw_chat(payload)
                elif runtime in {"opencode", "open-code", "opencode-native", "opencode-go"}:
                    result = self._run_opencode_chat(payload)
                elif runtime in _facade.MANAGED_CLI_SPECS:
                    result = self._run_managed_cli_chat(
                        payload,
                        runtime_id=runtime,
                    )
                elif runtime == "codex":
                    result = self._run_codex_chat(payload)
                elif runtime in {"cursor", "cursor-agent"}:
                    result = self._run_cursor_chat(payload)
                else:
                    raise RuntimeError(
                        f"Unsupported chat runtime: {runtime}"
                    )
            except Exception as exc:
                from .chat_run_control import ChatRunCancelled
                if isinstance(exc, ChatRunCancelled):
                    cancellation_exc = exc
                    route = self._chat_route(payload)
                    process_stopped = bool(getattr(exc, "process_tree_stopped", False))
                    process_reaped = bool(getattr(exc, "process_reaped", False))
                    cancellation_confirmed = process_stopped and process_reaped
                    result = {
                        "reply": str(exc) if cancellation_confirmed else str(exc) + " The stop is unconfirmed: Neyvia could not see the program close. Check it is closed before sending again.",
                        "runtime": runtime or "unknown",
                        "sessionId": _facade._safe_identifier(payload.get("sessionId") or "neyvia_chat"),
                        "route": route,
                        "requestedRoute": {
                            "runtime": runtime or "unknown",
                            "provider": route.get("provider") or "",
                            "model": route.get("model") or route.get("model_id") or "",
                            "effort": route.get("effort") or "",
                        },
                        "status": "cancelled" if cancellation_confirmed else "stop_unconfirmed",
                        "error": str(exc) if cancellation_confirmed else "Stop was requested, but runtime process termination could not be confirmed.",
                        "recovery": {**exc.recovery,
                                     "processTreeStopped": process_stopped,
                                     "processReaped": process_reaped},
                        "processId": getattr(exc, "process_id", None),
                        "startedAt": str(getattr(exc, "started_at", "") or runtime_started_at),
                        "endedAt": str(getattr(exc, "ended_at", "") or _facade._utc_now()),
                        "processStopped": cancellation_confirmed,
                        "elapsedMs": int(getattr(exc, "elapsed_ms", 0) or (_facade.time.perf_counter() - runtime_started) * 1000),
                        "toolTimeline": [{
                            "kind": "runtime.cancelled" if cancellation_confirmed else "runtime.cancel_failed",
                            "at": _facade._utc_now(),
                            "summary": str(exc) if cancellation_confirmed else "Stop was requested, but process termination is unconfirmed.",
                            "status": "cancelled" if cancellation_confirmed else "failed",
                        }],
                        "filesChanged": [],
                    }
                elif not isinstance(exc, RuntimeError):
                    raise
                else:
                    route = self._chat_route(payload)
                    from .model_capacity import is_capacity
                    exact_route = bool(
                        runtime == "antigravity"
                        or is_capacity(str(exc))
                        or payload.get("exactRoute")
                        or str(payload.get("routePolicy") or "").strip().lower() == "exact"
                        or payload.get("allowRuntimeFallback") is not True
                    )
                    codex_status = (
                        _facade._codex_cli_login_status()
                        if not exact_route and runtime != "codex" and route.get("provider") == "openai-codex"
                        else {"authenticated": False}
                    )
                    if codex_status.get("authenticated") and not exact_route:
                        failed_at = _facade._utc_now()
                        fallback = self._run_codex_chat(payload)
                        fallback["requestedRuntime"] = runtime
                        fallback["runtimeFallback"] = {
                            "from": runtime,
                            "to": "codex",
                            "reason": str(exc),
                            "at": failed_at,
                        }
                        fallback["toolTimeline"] = [
                            {
                                "kind": "runtime.fallback",
                                "at": failed_at,
                                "summary": (
                                    f"{runtime or 'requested runtime'} failed; "
                                    "continued through authenticated Codex CLI."
                                ),
                                "status": "completed",
                            },
                            *list(fallback.get("toolTimeline") or []),
                        ]
                        result = fallback
                    else:
                        offered = ""
                        if "_approvalAvailable" in payload:  # a chat on the screen, which has a model list
                            from .connected_sessions.neyvia_options import connected_instead
                            offered = connected_instead(self.root, self, runtime, str(route.get("provider") or ""))
                        elapsed_ms = int(
                            getattr(exc, "elapsed_ms", 0)
                            or (_facade.time.perf_counter() - runtime_started) * 1000
                        )
                        result = {
                            "reply": "",
                            "runtime": runtime or "unknown",
                            "sessionId": _facade._safe_identifier(
                                payload.get("sessionId") or "neyvia_chat"
                            ),
                            "route": route,
                            "requestedRoute": {
                                "runtime": runtime or "unknown",
                                "provider": route.get("provider") or "",
                                "model": route.get("model") or route.get("model_id") or "",
                                "effort": route.get("effort") or "",
                            },
                            "exactRoute": exact_route,
                            "status": "failed",
                            "error": str(exc) + offered,
                            "elapsedMs": elapsed_ms,
                            "startedAt": str(getattr(exc, "started_at", "") or runtime_started_at),
                            "endedAt": str(getattr(exc, "ended_at", "") or _facade._utc_now()),
                            "processId": getattr(exc, "process_id", None),
                            "command": (
                                "Not launched"
                                if "not found" in str(exc).lower()
                                else "Runtime failed before a readable reply"
                            ),
                            "toolTimeline": [
                                {
                                    "kind": "runtime.error",
                                    "at": _facade._utc_now(),
                                    "summary": str(exc)[:240],
                                    "status": "failed",
                                }
                            ],
                            "filesChanged": [],
                        }
            if str(payload.get("_permissionMode") or "read-only") == "read-only" and not payload.get("_allowMutation"):
                from .external_cli_bridge import read_only_note
                if note := read_only_note(str(result.get("runtime") or runtime)):
                    result["accessNote"] = note
            if not str(result.get("status") or "").strip():
                result["status"] = "completed" if str(result.get("reply") or "").strip() else "failed"
            effective_runtime = str(result.get("runtime") or runtime)
            delegation = self._resolve_chat_runtime_delegation(
                payload,
                effective_runtime,
            )
            if delegation is not None:
                result["runtimeDelegation"] = delegation
            from .neyvia_ecosystem import infer_task_prompt_profile
            requested_profile = str(
                payload.get("systemPromptProfile")
                or payload.get("system_prompt_profile")
                or payload.get("taskProfile")
                or ""
            ).strip().lower()
            result["promptProfile"] = infer_task_prompt_profile(
                str(payload.get("message") or ""),
                requested_profile=requested_profile if requested_profile and requested_profile != "auto" else None,
            )
            result = _facade._redact_chat_attachment_paths(result, staged_context)
            if loop_run:
                self._finish_task_loop(loop_run, result, _facade.time.perf_counter() - runtime_started)
            result["compartment"] = self._save_chat_compartment(
                storage_payload,
                result,
            )
            if result.get('status') == 'completed':
                try:
                    from .neyvia_memory_tools import chat_context
                    from .project_wall import refresh_map
                    workspace = _facade.Path(str(storage_payload.get('workspacePath') or self.root))
                    run_id = str(storage_payload.get('turnId') or storage_payload.get('assistantTurnId') or '')
                    scope = chat_context(self.root, self.username, workspace, '', run_id)
                    refresh_map(scope, {**result, 'runId': run_id})
                except Exception:  # noqa: BLE001 - any error, not just I/O: the turn already completed
                    pass  # optional memory cannot turn a completed chat into a failure
            if persistence_ids is not None:
                result = self._persist_agent_chat_result(
                    storage_payload,
                    persistence_ids,
                    result,
                )
            if cancellation_exc is not None:
                cancellation_exc.cancelled_result = result
                raise cancellation_exc
            return result
        finally:
            attachment_stage.__exit__(None, None, None)
            if persistence_ids is not None:
                self._finish_agent_chat_persistence(persistence_ids)


    def _persist_runtime_handback(
        self,
        invocation: dict[str, Any],
    ) -> dict[str, Any]:
        """Carry a runtime return into the durable parent conversation."""
        _facade = _backend_facade()

        from . import runtime_handback

        parent_session_id = str(invocation.get("parentSessionId") or "").strip()
        if not parent_session_id:
            return {
                "schema": "neyvia.runtime.handback/1",
                "invocationId": invocation.get("invocationId"),
                "runtime": invocation.get("runtime") or "unknown",
                "persistence": {
                    "status": "deferred",
                    "reason": "The invocation has no parent conversation.",
                },
            }

        try:
            parent = self.conversation_store.get_conversation(
                parent_session_id,
                include_turns=True,
            )
        except KeyError:
            return {
                "schema": "neyvia.runtime.handback/1",
                "invocationId": invocation.get("invocationId"),
                "runtime": invocation.get("runtime") or "unknown",
                "parentSessionId": parent_session_id,
                "persistence": {
                    "status": "deferred",
                    "reason": "The parent conversation is not available yet.",
                },
            }

        already_carried: set[str] = set()
        for turn in parent.get("turns") or []:
            metadata = turn.get("metadata") if isinstance(turn, dict) else None
            if not isinstance(metadata, dict):
                continue
            digest = str(metadata.get("handbackDigest") or "").strip()
            if digest:
                already_carried.add(digest)
            already_carried.update(
                str(item).strip()
                for item in metadata.get("handbackDigests") or []
                if str(item).strip()
            )

        handback = runtime_handback.build_handback(
            invocation,
            already_carried=already_carried,
        )
        if handback["carriedCount"] == 0:
            return {
                **handback,
                "persistence": {
                    "status": "empty" if handback["empty"] else "already-carried",
                    "conversationId": parent_session_id,
                    "turnCount": 0,
                },
            }

        carried = handback["carried"]
        changed_files = [row["item"] for row in carried.get("changes") or []]
        proof_artifacts = [row["item"] for row in carried.get("artifacts") or []]
        receipts = [row["item"] for row in carried.get("receipts") or []]
        new_digests = [
            row["digest"]
            for kind in runtime_handback.CARRIED_KINDS
            for row in carried.get(kind) or []
        ]
        transcript_rows = runtime_handback.handback_messages(handback)
        if not transcript_rows:
            transcript_rows = [
                {
                    "role": "assistant",
                    "author": handback["runtime"],
                    "content": handback["summary"],
                    "source": "runtime-handback",
                    "origin": {
                        "runtime": handback["runtime"],
                        "invocationId": handback["invocationId"],
                        "kind": "summary",
                    },
                    "digest": new_digests[0],
                }
            ]

        inserted: list[str] = []
        for index, row in enumerate(transcript_rows):
            is_last = index == len(transcript_rows) - 1
            turn_receipt = None
            if is_last and (changed_files or proof_artifacts or receipts):
                latest_receipt = receipts[-1] if receipts and isinstance(receipts[-1], dict) else {}
                turn_receipt = {
                    **latest_receipt,
                    "status": latest_receipt.get("status") or invocation.get("state") or "returned",
                    "runtime": invocation.get("runtime"),
                    "model": invocation.get("model"),
                    "changedFiles": changed_files,
                    "proofArtifacts": proof_artifacts,
                }
            digest = str(row.get("digest") or new_digests[0])
            turn_id = _facade._safe_identifier(
                f"handback_{invocation.get('invocationId')}_{digest}",
                "handback",
            )
            self.conversation_store.append_turn(
                parent_session_id,
                role=str(row.get("role") or "assistant"),
                content=str(row.get("content") or handback["summary"]),
                detail=handback["summary"] if is_last else "",
                source="runtime-handback",
                turn_kind="runtime-handback",
                metadata={
                    "author": row.get("author") or handback["runtime"],
                    "runtime": handback["runtime"],
                    "invocationId": handback["invocationId"],
                    "origin": row.get("origin") or {},
                    "handbackDigest": digest,
                    "handbackDigests": new_digests if is_last else [digest],
                    "turnReceipt": turn_receipt,
                    "chips": ["Runtime hand-back"],
                },
                turn_id=turn_id,
                idempotent=True,
            )
            inserted.append(turn_id)

        return {
            **handback,
            "persistence": {
                "status": "persisted",
                "conversationId": parent_session_id,
                "turnCount": len(inserted),
                "turnIds": inserted,
            },
        }
