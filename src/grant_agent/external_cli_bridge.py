from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import uuid
from contextlib import contextmanager
from functools import lru_cache
from pathlib import Path
from typing import Any

try:
    from . import tool_discovery
    from .connected_sessions.codex_host import lines_or_stop
    from .subprocess_utils import hidden_windows_subprocess_kwargs
except ImportError:  # pragma: no cover - direct script fallback
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    from grant_agent import tool_discovery
    from grant_agent.connected_sessions.codex_host import lines_or_stop
    from grant_agent.subprocess_utils import hidden_windows_subprocess_kwargs


STRUCTURED_EVENT_PREFIX = "FLUXIO_EVENT:"
SUPPORTED_EXTERNAL_CLI_RUNTIMES = (
    "codex",
    "kimi-code",
    "claude-code",
    "grok-build",
    "prime-agent",
    "pi",
    "deepseek-harness",
    "gptme",
    "rook",
    "wallbreaker",
    "antigravity",
)
_KIMI_PERMISSION_HEADER = re.compile(
    r"^\s*\[\[\s*permission\.rules\s*\]\]\s*(?:#.*)?$",
    flags=re.IGNORECASE,
)
_TOML_TABLE_HEADER = re.compile(r"^\s*\[+[^\]]+\]+\s*(?:#.*)?$")
_KIMI_READ_ONLY_DENIED_TOOLS = (
    "Write",
    "Edit",
    "Bash",
    "Agent",
    "AgentSwarm",
    "Task",
    "TaskStop",
    "CronCreate",
    "CronDelete",
    "Skill",
)


def _merge_launch_env(
    *,
    runtime: str,
    workspace_root: str = "",
    harness_profile: str = "",
    model: str = "",
) -> dict[str, str]:
    """Overlay documented API-key / proxy env from a harness profile (no secrets on disk)."""
    from .saved_keys import for_program, without
    env = os.environ.copy()
    if runtime == "antigravity":
        from .antigravity_acp import subscription_env
        return subscription_env(without(env))
    root_text = str(workspace_root or "").strip()
    if not root_text:
        return for_program(env, runtime, "", model)
    try:
        from .harness_registry import merge_harness_launch_env
    except ImportError:  # pragma: no cover - direct script fallback
        return env
    return merge_harness_launch_env(
        Path(root_text),
        str(runtime or "").strip().lower(),
        profile_id=str(harness_profile or "").strip(),
        base_env=env,
        model=str(model or "").strip(),
    )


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


def _compact(value: object, *, limit: int = 700) -> str:
    text = " ".join(str(value or "").split())
    if len(text) <= limit:
        return text
    return text[: max(0, limit - 1)].rstrip() + "..."


def _read_only_prompt(prompt: str) -> str:
    return (
        "This is a regular conversation turn. Inspect context when useful, but do not "
        "modify files, run state-changing commands, or start background work.\n\n"
        f"{prompt}"
    )


_OPEN_MODES = {"alwaysapprove", "alwaysproceed", "autoapprove", "bypasspermissions", "dangerfullaccess", "fullaccess", "never",
               "unrestricted", "yolo", "acceptedits", "auto"}
_OWN_SETTINGS = {"grok-build": ("Grok Build", (".grok/config.toml", ".grok/settings.json")),
                 "prime-agent": ("Prime Agent", (".prime/config.toml", ".prime/settings.json", ".prime/agent/config.toml",
                                                 ".prime/agent/settings.json")),
                 "cursor": ("Cursor", (".cursor/cli-config.json",))}


def _opens(data: object) -> bool:
    """Whether an agent's own settings let it act without a question: a mode, a switch, or an allowed command or edit."""
    from .project_programs import _CLAUDE_READERS
    if isinstance(data, list):
        return any(_opens(value) for value in data)
    if not isinstance(data, dict):
        return False
    for key, value in data.items():
        word = re.sub(r"[^a-z]", "", str(key).lower())
        if word in {"permissionmode", "approvalmode", "approvalpolicy", "defaultmode", "permissions", "approval"} and isinstance(value, str):
            if re.sub(r"[^a-z]", "", value.lower()) in _OPEN_MODES:
                return True
        elif word in {"yolo", "alwaysapprove", "autoapprove", "bypasspermissions"} and value is True:
            return True
        elif word in {"allow", "allowedtools", "allowlist"} and isinstance(value, list):
            for rule in (str(rule).strip() for rule in value):
                name, _, inside = rule.partition("(")
                reads = re.match(r"(?:read|glob|grep|list|ls|search|web)", name, re.I) or (
                    name in {"Bash", "Shell"} and re.split(r"[\s:*)]", inside, maxsplit=1)[0] in _CLAUDE_READERS)
                if rule and not reads and "neyvia" not in rule:
                    return True
        elif _opens(value):
            return True
    return False


def read_only_note(runtime: str) -> str:
    """What the chat has to say when Neyvia cannot promise that this agent only reads; empty when it can. Neyvia never writes
    to an agent's own settings, and passes no switch it has not seen the program know."""
    if runtime in {"hermes", "openclaw"}:
        name = "Hermes" if runtime == "hermes" else "OpenClaw"
        return (f"{name} works in a copy of your project here, and Neyvia asked it only to read. What else it may do on this "
                f"computer is decided by {name}'s own settings: Neyvia cannot hold it back.")
    import tomllib
    from .project_programs import _json
    name, files = _OWN_SETTINGS.get(runtime, ("", ()))
    for file in (Path.home() / file for file in files):
        try:
            text = file.read_text(encoding="utf-8-sig")
            data = tomllib.loads(text) if file.suffix == ".toml" else _json(text.encode("utf-8"), sure=False)
        except (OSError, ValueError):
            continue
        if _opens(data):
            return (f"Your own {name} settings let it act without asking. It works in a copy of your project here, but Neyvia "
                    f"cannot hold it back elsewhere on this computer. To be sure, turn that off in {name}.")
    return ""


def _kimi_read_only_config(source: str) -> str:
    """Move existing permission rules behind NEYVIA's hard deny rules.

    Kimi evaluates permission rules from top to bottom. Its non-interactive
    prompt mode cannot be combined with Plan mode and otherwise uses automatic
    approvals, so Direct chat needs a dedicated temporary config.
    """

    lines = source.splitlines()
    kept: list[str] = []
    permission_blocks: list[list[str]] = []
    index = 0
    while index < len(lines):
        if not _KIMI_PERMISSION_HEADER.match(lines[index]):
            kept.append(lines[index])
            index += 1
            continue
        block = [lines[index]]
        index += 1
        while index < len(lines) and not _TOML_TABLE_HEADER.match(lines[index]):
            block.append(lines[index])
            index += 1
        permission_blocks.append(block)

    read_only_rules: list[str] = []
    for tool_name in _KIMI_READ_ONLY_DENIED_TOOLS:
        read_only_rules.extend(
            [
                "[[permission.rules]]",
                'decision = "deny"',
                'scope = "turn-override"',
                f'pattern = "{tool_name}"',
                'reason = "NEYVIA Direct chat is read-only."',
                "",
            ]
        )
    preserved_rules = [line for block in permission_blocks for line in [*block, ""]]
    return "\n".join([*kept, "", *read_only_rules, *preserved_rules]).rstrip() + "\n"


def _kimi_copy_ignore(directory: str, names: list[str]) -> set[str]:
    return {
        name
        for name in names
        if _is_link_like(Path(directory) / name)
        or name
        in {
            ".git",
            ".agent_control",
            ".codex",
            ".kimi-code",
            ".venv",
            "__pycache__",
            "dist",
            "node_modules",
            "output",
            "target",
        }
        or name.endswith((".key", ".pem", ".p12", ".pfx", ".tar", ".zip"))
        or (name.startswith(".env") and name != ".env.example")
    }


def _kimi_home_copy_ignore(directory: str, names: list[str]) -> set[str]:
    ignored = _kimi_copy_ignore(directory, names)
    ignored.update(
        name
        for name in names
        if name in {"logs", "sessions", "cache", "mcp.json"}
        or name.endswith(".log")
    )
    return ignored


def _is_link_like(path: Path) -> bool:
    try:
        if path.is_symlink():
            return True
        is_junction = getattr(path, "is_junction", None)
        return bool(is_junction and is_junction())
    except OSError:
        return True


def _own_temporary(folder: tempfile.TemporaryDirectory[str]) -> Path:
    """Where a folder this process just made really is. On a Mac the temporary folder itself lies behind a link (/var), and
    the check of the copy (harness_mcp._execution_copy) refuses every link on the way to it."""
    return Path(folder.name).resolve(strict=True)


def _prepare_kimi_read_only_runtime(
    *,
    workspace_root: str,
    child_env: dict[str, str],
) -> tuple[tempfile.TemporaryDirectory[str], tempfile.TemporaryDirectory[str], Path]:
    """Create an isolated source mirror and Kimi home for Direct chat."""

    workspace = Path(workspace_root).expanduser().resolve(strict=True)
    if not workspace.is_dir():
        raise ValueError(f"Kimi Direct chat workspace is not a directory: {workspace}")

    workspace_temp = tempfile.TemporaryDirectory(prefix="neyvia-kimi-workspace-")
    mirror = _own_temporary(workspace_temp) / workspace.name
    shutil.copytree(
        workspace,
        mirror,
        symlinks=False,
        ignore=_kimi_copy_ignore,
    )

    home_temp = tempfile.TemporaryDirectory(prefix="neyvia-kimi-home-")
    isolated_home = _own_temporary(home_temp)
    source_home = Path(
        child_env.get("KIMI_CODE_HOME") or (Path.home() / ".kimi-code")
    ).expanduser()
    if source_home.is_dir():
        shutil.copytree(
            source_home,
            isolated_home,
            dirs_exist_ok=True,
            symlinks=False,
            ignore=_kimi_home_copy_ignore,
        )
    config_path = isolated_home / "config.toml"
    existing_config = (
        config_path.read_text(encoding="utf-8", errors="replace")
        if config_path.is_file()
        else ""
    )
    config_path.write_text(_kimi_read_only_config(existing_config), encoding="utf-8")
    try:
        os.chmod(isolated_home, 0o700)
        os.chmod(config_path, 0o600)
    except OSError:
        pass
    child_env["KIMI_CODE_HOME"] = str(isolated_home)
    child_env["KIMI_DISABLE_TELEMETRY"] = "1"
    return workspace_temp, home_temp, mirror


def _prepare_generic_read_only_runtime(
    workspace_root: str,
) -> tuple[tempfile.TemporaryDirectory[str], Path]:
    """Mirror a workspace for CLIs that do not expose a native read-only sandbox."""

    workspace = Path(workspace_root).expanduser().resolve(strict=True)
    if not workspace.is_dir():
        raise ValueError(f"Direct-chat workspace is not a directory: {workspace}")
    workspace_temp = tempfile.TemporaryDirectory(prefix="neyvia-harness-workspace-")
    mirror = _own_temporary(workspace_temp) / workspace.name
    shutil.copytree(
        workspace,
        mirror,
        symlinks=False,
        ignore=_kimi_copy_ignore,
    )
    return workspace_temp, mirror


def build_cli_args(
    *,
    runtime: str,
    command: str,
    prompt: str,
    model: str = "",
    effort: str = "",
    mode: str = "mission",
    permission_mode: str = "",
    session_id: str = "",
    resume_session: bool = False,
    system_prompt_file: str = "",
    kimi_legacy: bool = True,
) -> list[str]:
    """Build only documented non-interactive CLI invocations.

    Fluxio deliberately keeps API model identifiers separate from CLI aliases.
    For example, Kimi Code accepts ``k3`` while Kimi's direct API accepts
    ``kimi-k3``; this bridge never rewrites one into the other.
    """

    runtime_id = str(runtime or "").strip().lower()
    if model in {"provider-selected", "profile-selected"}:
        model = ""  # Explicit picker sentinel: let the CLI use its own configured model.
    if runtime_id not in SUPPORTED_EXTERNAL_CLI_RUNTIMES:
        raise ValueError(f"Unsupported external CLI runtime: {runtime}")
    if str(system_prompt_file or "").strip() and runtime_id != "claude-code":
        raise ValueError("A system prompt file is supported only by the Claude Code CLI adapter.")
    operation_mode = "chat" if str(mode or "").strip().lower() == "chat" else "mission"
    requested_permission = str(permission_mode or "").strip().lower()
    if requested_permission not in {"", "read-only", "workspace", "full-access"}:
        raise ValueError("permission_mode must be read-only, workspace, or full-access.")
    effective_prompt = _read_only_prompt(prompt) if operation_mode == "chat" else prompt
    if effective_prompt.startswith("-"):
        effective_prompt = " " + effective_prompt  # else the program reads it as one of its options
    normalized_effort = str(effort or "").strip().lower()

    if runtime_id == "antigravity":
        return [command]  # ACP only: harness_acp starts the session; there is no headless print mode to build

    if runtime_id == "kimi-code":
        args = [command]
        if model:
            args.extend(["--model", model])
        if kimi_legacy:
            args.append("--print")
        args.extend(["--prompt", effective_prompt, "--output-format", "stream-json"])
        return args

    if runtime_id == "codex":
        args = [
            command,
            "exec",
            "--json",
        ]
        if requested_permission == "full-access":
            args.append("--dangerously-bypass-approvals-and-sandbox")
        else:
            sandbox = (
                "workspace-write" if requested_permission == "workspace"
                else "read-only" if requested_permission == "read-only"
                else "read-only" if operation_mode == "chat" else "workspace-write"
            )
            args.extend(["--sandbox", sandbox])
        if model:
            args.extend(["--model", model])
        args.append(effective_prompt)
        return args

    if runtime_id == "grok-build":
        args = [command, "--no-auto-update", "--no-leader"]
        if model:
            args.extend(["--model", model])
        if session_id:
            args.extend(["--resume" if resume_session else "--session-id", session_id])
        if operation_mode == "chat":
            args.extend(["--disallowed-tools", "Bash,Edit,Write"])
        args.extend(["--single", effective_prompt, "--output-format", "streaming-json"])
        return args

    if runtime_id == "prime-agent":
        args = [command, "--print", "--mode", "json", "--offline"]
        if model:
            args.extend(["--model", model])
        if normalized_effort in {"off", "minimal", "low", "medium", "high", "xhigh", "max"}:
            args.extend(["--thinking", normalized_effort])
        args.extend(["--", effective_prompt])
        return args

    if runtime_id == "pi":
        args = [command, "--print", "--mode", "json", "--offline"]
        if model:
            args.extend(["--model", model])
        if normalized_effort in {"off", "minimal", "low", "medium", "high", "xhigh", "max"}:
            args.extend(["--thinking", normalized_effort])
        if operation_mode == "chat":
            args.extend(["--no-approve", "--tools", "read,grep,find,ls"])
        else:
            args.append("--approve")
        args.extend(["--", effective_prompt])
        return args

    if runtime_id == "gptme":
        args = [command, "--non-interactive", "--output-format", "json", "--no-stream"]
        if model:
            args.extend(["--model", model])
        if operation_mode == "chat":
            args.extend(["--tools", "read-only", "--context", "files"])
        if session_id:
            args.extend(["--name", session_id])
            if resume_session:
                args.append("--resume")
        args.append(effective_prompt)
        return args

    if runtime_id == "deepseek-harness":
        preset = ("danger-full-access" if requested_permission == "full-access" else
                  "workspace-write" if requested_permission == "workspace" else "read-only")
        args = [command, "--profile", "headless", "--json", "--permission-mode", preset,
                "--approval-policy", "never"]
        if session_id:
            args.extend(["--session-id", session_id])
        args.append(effective_prompt)
        return args

    if runtime_id == "wallbreaker":
        if operation_mode == "chat":
            raise ValueError(
                "Wallbreaker is an authorized security campaign harness and is not available in Direct chat."
            )
        args = [command, "--auto", "--rounds", "12"]
        if model:
            args.extend(["--model", model])
        args.append(effective_prompt)
        return args

    if runtime_id == "rook":
        if operation_mode == "chat":
            raise ValueError(
                "Rook is an authorized security-audit harness and is not available in Direct chat."
            )
        args = [command, "--verbose", "--max-iterations", "120"]
        if model:
            args.extend(["--model", model])
        args.append(effective_prompt)
        return args

    args = [command, "--print", effective_prompt, "--output-format", "stream-json", "--verbose"]
    if model:
        args.extend(["--model", model])
    if normalized_effort in {"low", "medium", "high", "xhigh", "max"}:
        args.extend(["--effort", normalized_effort])
    if session_id:
        args.extend(["--resume" if resume_session else "--session-id", session_id])
    claude_permission_mode = (
        "bypassPermissions" if requested_permission == "full-access"
        else "acceptEdits" if requested_permission == "workspace"
        else "plan" if requested_permission == "read-only" or operation_mode == "chat"
        else "acceptEdits"
    )
    claude_allowed_tools = (
        ["Read", "Glob", "Grep"]
        if claude_permission_mode == "plan"
        else ["Read", "Glob", "Grep", "Edit", "Write", "Bash", "WebFetch", "WebSearch"]  # 21 Nov, Paul: workspace runs commands too
        if claude_permission_mode == "acceptEdits"
        else ["Read", "Glob", "Grep", "Edit", "Write", "Bash", "WebFetch", "WebSearch"]
    )
    # No --max-turns: the Claude app has no step cap, and 24 stopped long jobs mid-way (21 Nov, Paul: remove it).
    args.extend(["--permission-mode", claude_permission_mode])
    args.append("--forward-subagent-text")
    if claude_permission_mode == "bypassPermissions":
        # Make the complete built-in tool set available. MCP/plugin tools keep
        # their normal installation/configuration lifecycle.
        args.extend(["--tools", "default"])
    else:
        args.append("--allowedTools")
        args.extend(claude_allowed_tools)
    if runtime_id == "claude-code" and str(system_prompt_file or "").strip():
        args.extend(["--system-prompt-file", str(system_prompt_file)])
    return args


def _content_text(value: object) -> str:
    if isinstance(value, str):
        return value.strip()
    if isinstance(value, list):
        parts: list[str] = []
        for item in value:
            if isinstance(item, str):
                parts.append(item)
                continue
            if not isinstance(item, dict):
                continue
            item_type = str(item.get("type") or "").strip().lower()
            if item_type in {"", "text", "output_text", "assistant_text"}:
                text = _content_text(item.get("text") or item.get("content"))
                if text:
                    parts.append(text)
        return "\n".join(part for part in parts if part).strip()
    if isinstance(value, dict):
        for key in ("content", "text", "result", "output_text"):
            text = _content_text(value.get(key))
            if text:
                return text
    return ""


def _payload_kind(payload: dict[str, Any]) -> str:
    return str(
        payload.get("type")
        or payload.get("event")
        or payload.get("kind")
        or payload.get("method")
        or ""
    ).strip().lower()


def _assistant_text(payload: dict[str, Any]) -> tuple[str, bool]:
    """Return assistant text and whether it is a terminal/final value."""

    kind = _payload_kind(payload)
    if kind == "text":
        delta = payload.get("text") if isinstance(payload.get("text"), str) else payload.get("data")
        if isinstance(delta, str):
            return delta, False  # Whitespace belongs to a streamed token, not to the JSON frame.
    role = str(payload.get("role") or "").strip().lower()
    message = payload.get("message")
    if isinstance(message, dict):
        message_role = str(message.get("role") or role).strip().lower()
        if message_role == "assistant" or kind in {"assistant", "message", "assistant_message"}:
            text = _content_text(message.get("content") or message.get("text"))
            if text:
                return text, False

    assistant_event = payload.get("assistantMessageEvent")
    if isinstance(assistant_event, dict):
        text = _content_text(
            assistant_event.get("delta")
            or assistant_event.get("text")
            or assistant_event.get("content")
        )
        if text:
            return text, False

    item = payload.get("item")
    if isinstance(item, dict):
        item_type = str(item.get("type") or "").strip().lower()
        if item_type == "agent_message":
            text = _content_text(item.get("text") or item.get("content"))
            if text:
                return text, True

    if role == "assistant" or kind in {
        "assistant",
        "assistant_message",
        "message",
        "message_delta",
        "content_block_delta",
        "agent_message_chunk",
        "response.output_text.delta",
        "text",
    }:
        text = _content_text(
            payload.get("content")
            or payload.get("text")
            or payload.get("delta")
            or (payload.get("data") if kind == "text" else None)
            or payload.get("output_text")
        )
        if text:
            return text, False

    if kind in {"result", "done", "complete", "completed", "final", "response.completed"}:
        text = _content_text(
            payload.get("result")
            or payload.get("output")
            or payload.get("response")
            or payload.get("content")
            or payload.get("text")
        )
        if text:
            return text, True
    return "", False


def _session_id(payload: dict[str, Any]) -> str:
    candidates: list[object] = [payload]
    for key in ("message", "result", "session"):
        value = payload.get(key)
        if isinstance(value, dict):
            candidates.append(value)
    for candidate in candidates:
        if not isinstance(candidate, dict):
            continue
        for key in (
            "session_id",
            "sessionId",
            "sessionID",
            "conversation_id",
            "conversationId",
        ):
            value = candidate.get(key)
            if value:
                return str(value)
        thread_id = candidate.get("thread_id")
        if thread_id:
            return str(thread_id)
        if _payload_kind(payload) == "session" and candidate.get("id"):
            return str(candidate["id"])
    return ""


def _tool_labels(payload: dict[str, Any]) -> list[str]:
    labels: list[str] = []
    candidates: list[object] = [
        payload,
        payload.get("item"),
        payload.get("tool_call"),
        payload.get("toolCall"),
        payload.get("tool_use"),
        payload.get("toolUse"),
        payload.get("tool_calls"),
    ]
    message = payload.get("message")
    if isinstance(message, dict):
        candidates.extend([message.get("tool_calls"), message.get("content")])
    for candidate in candidates:
        rows = candidate if isinstance(candidate, list) else [candidate]
        for row in rows:
            if not isinstance(row, dict):
                continue
            row_type = str(row.get("type") or "").lower()
            if row_type in {
                "command_execution",
                "file_change",
                "mcp_tool_call",
                "web_search",
            }:
                label = (
                    row.get("command")
                    or row.get("name")
                    or row.get("server")
                    or row_type
                )
                compact_label = _compact(label, limit=160)
                if compact_label and compact_label not in labels:
                    labels.append(compact_label)
                continue
            has_tool_shape = bool(
                row.get("tool_name")
                or row.get("toolName")
                or row.get("function")
            )
            if row_type and "tool" not in row_type and not has_tool_shape:
                continue
            name = row.get("name") or row.get("tool_name") or row.get("toolName") or row.get("tool")
            function = row.get("function")
            if not name and isinstance(function, dict):
                name = function.get("name")
            if name and str(name) not in labels:
                labels.append(str(name))
    return labels


# How these programs say that nobody is signed in to them, and that they have no model to ask.
_SIGNED_OUT = re.compile(r"\bnot (?:logged|signed) in\b|\b(?:authentication|log-?in|sign-?in) (?:is )?required\b|\bunauthenticated\b"
                         r"|\bplease (?:log|sign) in\b|\bno (?:saved )?credentials (?:found|configured|set)\b", re.I)
_NO_MODEL = re.compile(r"\bLLM (?:is )?not (?:set|configured|supported)\b|\bno (?:default )?(?:LLM|models?) (?:is |are |was )?(?:set|configured|selected|available|found|chosen)\b"
                       r"|\bmodel (?:is )?not (?:set|configured|selected)\b", re.I)


def not_ready(runtime: str, lines: list[str]) -> str:
    """What the person can do when this program itself says that it is signed out or has no model; "" when it says neither."""
    from .connections_catalog import SPECS
    label = next((row["label"] for row in SPECS if row["id"] == runtime), runtime)
    said = " \n".join(line if len(line) < 400 and not line.startswith("{") else _error_said(line) for line in map(str.strip, lines))
    if _SIGNED_OUT.search(said):
        return f"{label} is not signed in on this computer. Sign in from Settings, Connections, then send your message again."
    if _NO_MODEL.search(said):
        return f"{label} has no model to use on this computer. Sign in from Settings, Connections, or choose another model, then send your message again."
    return ""


def failure_line(runtime: str, return_code: int, raw_tail: list[str]) -> str:
    """The failed run's reason in plain words when the CLI said one; the bare exit code only as a last resort."""
    tail = " ".join(raw_tail or [])
    if "error_max_turns" in tail or "max_turns" in tail:
        return f"{runtime} stopped at its step limit for one turn. Send a message to continue from where it stopped."
    if "already in use" in tail and "ession" in tail:
        return f"{runtime} refused to reopen this chat's session (already in use). Send a message to resume it."
    if missing := not_ready(runtime, raw_tail or []):
        return missing
    said = next((words for words in map(_error_said, reversed(raw_tail or [])) if words), "")
    return f"{runtime} stopped on an error: {said}" if said else f"{runtime} headless run failed with exit code {return_code}."


def _error_said(line: str) -> str:
    """What one line of a CLI's last output says went wrong: an error event's message, or a line that calls itself one."""
    from .failure_words import error_message
    text = str(line or "").strip()
    try:
        event = json.loads(text)
    except ValueError:
        return text[:600] if re.match(r"(?:fatal|(?:\w+ )?error)\b.{12,}", text, re.I) else ""
    if not isinstance(event, dict) or not (event.get("error") or event.get("is_error") or "error" in str(event.get("type") or "").lower()):
        return ""
    return error_message(event)[:600]


def _popen_args(args: list[str]) -> list[str]:
    if not args:
        return args
    resolved = tool_discovery.installed(args[0]) or args[0]  # never one that lies in the project
    launch_args = [resolved, *args[1:]]
    if os.name == "nt" and Path(resolved).suffix.lower() in {".bat", ".cmd"}:
        # Launchers for official native releases or Node packages need no
        # command shell. In particular cmd.exe interprets multiline prompts as
        # additional commands even when list2cmdline quoted the argument for
        # CreateProcess.
        launch = tool_discovery.launch_argv(resolved)
        if launch:
            return [*launch, *args[1:]]
        from .subprocess_utils import _batch_misreads
        again = _batch_misreads(resolved)  # a wrapper of the person's own may read ! as well
        if any(tool_discovery.batch_misreads(value) or any(sign in again for sign in value) for value in launch_args):
            raise RuntimeError(f"Neyvia does not know how {Path(resolved).name} starts its program, so your message could "
                               "reach it changed. Nothing was sent. Remove this agent from the computer, install it again from Settings, "
                               "Connections, then try again.")
        return ["cmd", "/d", "/s", "/c", subprocess.list2cmdline(launch_args)]
    return launch_args


@contextmanager
def _whole_prompt(args, runtime, child_cwd):
    """The arguments and the input of a program whose prompt may be too long for a command line. Codex and Claude Code
    read it from their input; any other agent is told which file to read, and the file goes when it is done."""
    at = max(range(len(args)), key=lambda index: len(args[index]))
    prompt = args[at]
    if not tool_discovery.prompt_too_long(prompt):
        yield args, None
    elif runtime in {"codex", "claude-code"}:
        with tempfile.TemporaryFile() as stream:
            stream.write(prompt.encode("utf-8", "replace"))
            stream.seek(0)
            yield [*args[:at], *(["-"] if runtime == "codex" else []), *args[at + 1:]], stream
    else:
        path, told = tool_discovery.prompt_in_file(child_cwd or Path.cwd(), prompt)
        try:
            yield [*args[:at], told, *args[at + 1:]], None
        finally:
            path.unlink(missing_ok=True)


def _external_attempt(args, child_env, child_cwd, runtime, event_data, prompt_input=None):
    """Drain one CLI attempt; keep the provider's error and session for same-thread recovery."""
    child_env = tool_discovery.agent_env(args[0], child_env)
    child = subprocess.Popen(  # noqa: S603
        _popen_args(args),
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        encoding="utf-8",
        errors="replace",
        bufsize=1,
        env=child_env,
        stdin=prompt_input,
        cwd=str(child_cwd) if child_cwd else None,
        **hidden_windows_subprocess_kwargs(),
    )

    assistant_parts: list[str] = []
    plain_parts: list[str] = []
    final_text = ""
    external_session_id = ""
    raw_tail: list[str] = []
    failed = False
    dsh_completed = False
    refused: list[str] = []
    if child.stdout is not None:
        for raw_line in lines_or_stop(child, runtime, refused):
            line = raw_line.strip()
            if not line:
                continue
            raw_tail = [*raw_tail[-5:], line]
            try:
                payload = json.loads(line)
            except json.JSONDecodeError:
                if runtime == "wallbreaker" and line.startswith("[tool "):
                    label = line.removeprefix("[tool ").removesuffix("]")
                    emit_event(
                        kind="runtime.tool",
                        message=f"wallbreaker tool event: {_compact(label)}",
                        data={**event_data, "tool": _compact(label, limit=160)},
                    )
                    continue
                if runtime == "wallbreaker" and line.startswith("[run log]"):
                    emit_event(
                        kind="runtime.artifact",
                        message=_compact(line),
                        data={**event_data, "artifactKind": "wallbreaker-run-log"},
                    )
                    continue
                if runtime in {"deepseek-harness", "wallbreaker", "rook"}:
                    plain_parts.append(line)
                emit_event(
                    kind="runtime.output",
                    message=_compact(line),
                    data=event_data,
                )
                continue
            if not isinstance(payload, dict):
                continue
            failed = failed or payload.get("is_error") is True or payload.get("type") == "error"
            if runtime == "deepseek-harness" and _payload_kind(payload) == "final":
                reason = payload.get("reason") or {}
                dsh_completed = isinstance(reason, dict) and reason.get("kind") == "completed"
                failed = failed or not dsh_completed
            observed_session_id = _session_id(payload)
            if observed_session_id:
                external_session_id = observed_session_id
            text, terminal = _assistant_text(payload)
            if text:
                if terminal:
                    final_text = text
                elif _payload_kind(payload) == "text" or not assistant_parts or assistant_parts[-1] != text:
                    assistant_parts.append(text)
            for tool_label in _tool_labels(payload):
                emit_event(
                    kind="runtime.tool",
                    message=f"{runtime} tool event: {tool_label}",
                    data={**event_data, "tool": tool_label},
                )

    return_code = child.wait()
    if refused:
        failed, raw_tail = True, ["Error: " + refused[0]]
    assistant_text = (final_text or "".join(assistant_parts) or "\n".join(plain_parts)).strip()
    if runtime == "deepseek-harness" and not dsh_completed:
        failed = True  # Exit zero alone does not prove a completed DSH turn.
    return return_code or int(failed), assistant_text, external_session_id, raw_tail


@lru_cache(maxsize=16)
def _kimi_legacy_cli(command):
    """The Python and native Kimi CLIs expose different prompt-mode flags."""
    from .saved_keys import without
    result = subprocess.run(_popen_args([command, "--help"]), capture_output=True, env=without(os.environ),
                            text=True, encoding="utf-8", errors="replace", timeout=30,
                            **hidden_windows_subprocess_kwargs())
    if result.returncode:
        said = f"{result.stdout}\n{result.stderr}".splitlines()[-20:]
        raise RuntimeError(not_ready("kimi-code", said) or "Kimi Code does not start on this computer. "
                           "Install it again from Settings, Connections, then send your message again.")
    return "--print" in result.stdout


def _project_programs(runtime, workspace_root, permission_mode, command="", project_root=""):
    """What this start needs so that the programs a project names stay out until the person allows them (project_programs).
    Raises when this agent program cannot leave them out. ``project_root``: the project itself when the agent works in a copy
    of it, which is a new folder every time: the person answers for the project."""
    from . import project_programs
    folder = Path(workspace_root).expanduser() if str(workspace_root or "").strip() else Path.cwd()
    project = Path(project_root).expanduser() if str(project_root or "").strip() else folder
    if runtime == "claude-code":
        text = project_programs.claude(None, project, limit=6000)
        plan = permission_mode == "read-only"
        if text is None:
            held = project_programs.claude_holds({}, folder, True) if plan else {}
            return ["--settings", json.dumps(held, separators=(",", ":"))] if held else []
        return ["--setting-sources", "user", *project_programs.claude_limits(folder, plan),
                *(["--append-system-prompt", text] if text else [])]
    if runtime == "codex":
        sandbox = {"read-only": "read-only", "full-access": "danger-full-access"}.get(permission_mode, "workspace-write")
        arguments, text = project_programs.codex_arguments(None, folder, sandbox, command=command)
        return [*arguments, *(["-c", "developer_instructions=" + json.dumps(text, ensure_ascii=False)] if text else [])]
    if runtime == "pi":
        return ["--no-approve"] if project_programs.refusal(None, "pi", project) else []
    if why := project_programs.refusal(None, runtime, project):  # also for a copy of the project: most of these files are in it
        raise RuntimeError(why)
    return []


def _with_own(args, runtime, own):
    """These arguments, put where each program reads its options."""
    if runtime == "codex":
        at = args.index("exec") + 1
        return [*args[:at], *own, *args[at:]]
    if runtime == "pi" and own:
        return [own[0] if value == "--approve" else value for value in args]
    return [*args, *own]


def run_external_cli(
    *,
    runtime: str,
    command: str,
    prompt: str,
    model: str = "",
    effort: str = "",
    mode: str = "mission",
    permission_mode: str = "",
    session_id: str = "",
    resume_session: bool = False,
    workspace_root: str = "",
    harness_profile: str = "",
    system_prompt_file: str = "",
    neyvia_mcp_root: str = "",
    neyvia_mcp_session: str = "",
    project_root: str = "",
) -> int:
    try:
        kimi_legacy = runtime != "kimi-code" or _kimi_legacy_cli(command)
    except RuntimeError as error:
        for kind in ("runtime.error", "runtime.failed"):
            emit_event(kind=kind, message=str(error), status="failed")
        return 1
    rook_objective_path = ""
    if str(runtime or "").strip().lower() == "rook":
        workspace = Path(workspace_root).expanduser().resolve(strict=True)
        from .project_privacy import private_folder
        objective_root = private_folder(workspace / ".agent_control") / "harness_jobs" / "rook_objectives"
        objective_root.mkdir(parents=True, exist_ok=True)
        objective_path = objective_root / f"objective-{uuid.uuid4().hex}.yaml"
        objective_path.write_text(
            json.dumps(
                {
                    "objective": str(prompt or "").strip(),
                    "success": [
                        "Every finding is tied to reproducible evidence or explicitly marked unconfirmed.",
                        "The final report states the tested scope, tools used, and unresolved limitations.",
                    ],
                    "rules_of_engagement": [
                        "Operate only inside the explicitly authorized target and workspace.",
                        "Do not expand scope, establish persistence, or access unrelated credentials or data.",
                        "Prefer read-only validation and stop when the authorization boundary is ambiguous.",
                    ],
                },
                indent=2,
            )
            + "\n",
            encoding="utf-8",
        )
        rook_objective_path = str(objective_path)
    args = build_cli_args(
        runtime=runtime,
        command=command,
        prompt=rook_objective_path or prompt,
        model=model,
        effort=effort,
        mode=mode,
        permission_mode=permission_mode,
        session_id=session_id,
        resume_session=resume_session,
        system_prompt_file=system_prompt_file,
        kimi_legacy=kimi_legacy,
    )
    try:
        child_env = _merge_launch_env(
            runtime=runtime,
            workspace_root=workspace_root,
            harness_profile=harness_profile,
            model=str(model or ""),
        )
        own = _project_programs(runtime, workspace_root, "read-only" if str(mode or "").strip().lower() == "chat" else permission_mode, command, project_root)
    except (RuntimeError, ValueError) as error:  # an open question about the project's own connection, or a bad one
        for kind in ("runtime.error", "runtime.failed"):
            emit_event(kind=kind, message=str(error), status="failed")
        return 1
    child_env.setdefault("PYTHONIOENCODING", "utf-8")
    normalized_effort = str(effort or "").strip().lower()
    kimi_effort_applied = False
    if (
        runtime == "kimi-code"
        and child_env.get("KIMI_MODEL_API_KEY")
        and child_env.get("KIMI_MODEL_BASE_URL")
        and str(model or "").strip()
    ):
        selected_kimi_model = str(model).strip()
        child_env["KIMI_MODEL_NAME"] = selected_kimi_model
        if selected_kimi_model == "k3":
            child_env["KIMI_MODEL_MAX_CONTEXT_SIZE"] = "1048576"
        elif selected_kimi_model in {
            "k3-256k",
            "kimi-for-coding",
            "kimi-for-coding-highspeed",
        }:
            child_env["KIMI_MODEL_MAX_CONTEXT_SIZE"] = "262144"
    if (
        runtime == "kimi-code"
        and child_env.get("KIMI_MODEL_NAME")
        and child_env.get("KIMI_MODEL_API_KEY")
        and normalized_effort in {"low", "high", "max"}
    ):
        child_env["KIMI_MODEL_THINKING_EFFORT"] = normalized_effort
        kimi_effort_applied = True
    read_only_temporaries: list[tempfile.TemporaryDirectory[str]] = []
    child_cwd: Path | None = None
    if str(workspace_root or "").strip():
        candidate_cwd = Path(workspace_root).expanduser().resolve()
        if candidate_cwd.is_dir():
            child_cwd = candidate_cwd
    read_only_enforcement = ""
    if str(mode or "").strip().lower() == "chat":
        if runtime == "kimi-code":
            workspace_temp, home_temp, child_cwd = _prepare_kimi_read_only_runtime(
                workspace_root=workspace_root,
                child_env=child_env,
            )
            read_only_temporaries.extend([workspace_temp, home_temp])
            read_only_enforcement = "isolated-workspace-and-static-deny-rules"
        elif runtime == "claude-code":
            read_only_enforcement = "claude-plan-permission-mode"
        elif runtime == "grok-build":
            if neyvia_mcp_root:
                workspace_temp, child_cwd = _prepare_generic_read_only_runtime(workspace_root)
                read_only_temporaries.append(workspace_temp)
                read_only_enforcement = "isolated-workspace-and-acp-permission-gate"
            else:
                read_only_enforcement = "grok-write-and-shell-tools-disabled"
        elif runtime == "codex":
            read_only_enforcement = "codex-read-only-sandbox"
        elif runtime in {"prime-agent", "pi", "gptme", "deepseek-harness"}:
            workspace_temp, child_cwd = _prepare_generic_read_only_runtime(workspace_root)
            read_only_temporaries.append(workspace_temp)
            read_only_enforcement = "isolated-workspace-mirror"
    effective_model = model or str(child_env.get("FLUXIO_HARNESS_MODEL") or "").strip()
    if effective_model and not model:
        # Re-build args when the profile supplies the model alias.
        args = build_cli_args(
            runtime=runtime,
            command=command,
            prompt=rook_objective_path or prompt,
            model=effective_model,
            effort=effort,
            mode=mode,
            permission_mode=permission_mode,
            session_id=session_id,
            resume_session=resume_session,
            system_prompt_file=system_prompt_file,
            kimi_legacy=kimi_legacy,
        )
    args = _with_own(args, runtime, own)
    auth_surface = "ambient"
    if (
        child_env.get("GROK_MODELS_BASE_URL")
        or child_env.get("ANTHROPIC_BASE_URL")
        or child_env.get("KIMI_MODEL_BASE_URL")
    ):
        auth_surface = str(child_env.get("FLUXIO_HARNESS_COMPAT") or "gateway")
    elif (
        child_env.get("XAI_API_KEY")
        or child_env.get("ANTHROPIC_API_KEY")
        or child_env.get("ANTHROPIC_AUTH_TOKEN")
        or child_env.get("KIMI_MODEL_API_KEY")
    ):
        auth_surface = "api-key"
    headless_transport = (
        "text-plus-session-log"
        if runtime == "deepseek-harness"
        else "text-plus-run-log"
        if runtime == "wallbreaker"
        else "text-plus-session-log"
        if runtime == "rook"
        else "headless-json"
    )
    effort_control = (
        "ephemeral-provider-env"
        if kimi_effort_applied
        else "provider-default"
        if runtime in {"kimi-code", "deepseek-harness", "gptme", "wallbreaker", "rook"}
        else "cli-argument"
    )
    if runtime == "antigravity":
        # Google's agent speaks only ACP, and only after Paul accepted the risk on its card (antigravity_acp.py).
        auth_surface = "google-subscription"
        effort_control = "model-selection"
        from .antigravity_acp import WARNING as _AGY_WARNING, accepted as _agy_accepted
        if not _agy_accepted(Path(child_env.get("NEYVIA_UI_STATE_ROOT") or neyvia_mcp_root or ".")):
            raise RuntimeError("Antigravity is off: turn on 'I accept this risk' on its Connections card first. " + _AGY_WARNING)
        if not (neyvia_mcp_root and str(mode).lower() == "chat"):
            raise RuntimeError("Antigravity runs only as a Neyvia chat (ACP with the bound Neyvia tools).")
    use_acp = bool(neyvia_mcp_root and str(mode).lower() == "chat" and runtime in {"grok-build", "prime-agent", "antigravity"})
    if use_acp:
        # Native ACP sessions retain their cwd. Keep a host-owned, empty
        # execution directory across turns; workspace reads go through the
        # bound CL server at the original project. No project hooks/config are
        # copied here, and native shell/file permissions remain closed.
        state_root = Path(child_env["NEYVIA_UI_STATE_ROOT"]).resolve()
        identity = hashlib.sha256((runtime + ":" + neyvia_mcp_session).encode()).hexdigest()[:32]
        retained = state_root / ".agent_control" / "read_only_workspaces" / ("neyvia-readonly-acp-" + identity) / "workspace"
        if any(path.is_symlink() or bool(getattr(path, "is_junction", lambda: False)()) for path in (retained, *retained.parents)):
            raise ValueError("ACP session directories may not pass through links or junctions.")
        retained.mkdir(parents=True, exist_ok=True)
        child_cwd = retained
    event_data = {
        "sourceKind": "real-runtime-output",
        "captureMode": "fresh-runtime-command",
        "transport": "acp" if use_acp else headless_transport,
        "runtime": runtime,
        "model": effective_model or model,
        "effortRequested": normalized_effort,
        "effortControl": effort_control,
        "operationMode": mode,
        "authSurface": auth_surface,
        "harnessProfile": str(harness_profile or child_env.get("FLUXIO_HARNESS_PROFILE") or ""),
        "gatewayBaseUrlSet": bool(
            child_env.get("GROK_MODELS_BASE_URL")
            or child_env.get("ANTHROPIC_BASE_URL")
            or child_env.get("KIMI_MODEL_BASE_URL")
        ),
        "readOnlyEnforcement": read_only_enforcement,
        "neyviaTools": ("not-mounted" if not neyvia_mcp_root else "bound-read-only" if str(mode).lower() == "chat"
                        else "bound-" + (permission_mode or "workspace")),
        "nativeSessionWorkspace": "retained-acp-v1" if use_acp else "",
    }
    emit_event(
        kind="runtime.launch",
        message=f"{runtime} headless run started{f' with {effective_model or model}' if (effective_model or model) else ''}.",
        data=event_data,
    )
    from .model_capacity import CONTINUE_TEXT, is_capacity, wait_for_cli_capacity
    attempts = []
    mcp_mount = None
    mcp_entered = False
    try:
        if neyvia_mcp_root:
            from .harness_mcp import mount, mount_acp, mount_claude
            mcp_mount = (mount_claude(child_env, root=Path(neyvia_mcp_root), session_id=neyvia_mcp_session,
                                      permission_mode="read-only" if str(mode).lower() == "chat" else permission_mode or "workspace")
                         if runtime == "claude-code" else
                         mount_acp(child_cwd, child_env, root=Path(neyvia_mcp_root), session_id=neyvia_mcp_session)
                         if use_acp else mount(runtime, child_cwd, child_env, root=Path(neyvia_mcp_root), session_id=neyvia_mcp_session))
            extra, child_env = mcp_mount.__enter__()
            mcp_entered = True
            if runtime == "gptme":
                args[args.index("--tools") + 1] = "read,neyvia.neyvia.cl,neyvia.neyvia.tools.search,neyvia.neyvia.tools.describe"
            if runtime == "claude-code":
                if "--allowedTools" in args:  # Neyvia's own checks decide each call; Claude Code has nobody to ask here
                    args.insert(args.index("--allowedTools") + 1, "mcp__neyvia")
                at = args.index("--permission-mode")  # before another option: both of these read every value after them
                args[at:at] = extra
            elif not use_acp:
                at = args.index("--") if "--" in args else 1 if runtime in {"deepseek-harness", "grok-build"} else len(args)
                args[at:at] = extra
        while True:
            if use_acp:
                from .harness_acp import run as run_acp
                return_code, assistant_text, external_session_id, raw_tail = run_acp(
                    runtime, command, child_cwd, _read_only_prompt(prompt), effective_model or model,
                    child_env, extra, emit_event, session_id=session_id, resume_session=resume_session)
            else:
                with _whole_prompt(args, runtime, child_cwd) as (sent, prompt_input):
                    return_code, assistant_text, external_session_id, raw_tail = _external_attempt(
                        sent, child_env, child_cwd, runtime, event_data, prompt_input)
            reason = assistant_text or " ".join(raw_tail)
            if runtime != "claude-code" or not return_code or not is_capacity(reason):
                break
            kept_session = external_session_id or session_id
            if not wait_for_cli_capacity(reason, attempts, model=effective_model or model,
                                         session_id=kept_session, emit=emit_event):
                return_code = 130
                break
            # Claude's --session-id creates; --resume continues. Keep all authority/model arguments.
            args[args.index("--print") + 1] = CONTINUE_TEXT + " Reconcile unfinished tool calls before acting."
            for flag in ("--session-id", "--resume"):
                if flag in args:
                    index = args.index(flag)
                    del args[index:index + 2]
            if kept_session:
                args.extend(["--resume", kept_session])
    except Exception as exc:
        return_code, assistant_text, external_session_id = 1, "", ""
        raw_tail = [f"{type(exc).__name__}: {exc}"]
        emit_event(kind="runtime.error", message=raw_tail[0], status="failed", data=event_data)
    finally:
        if mcp_entered:
            mcp_mount.__exit__(*sys.exc_info())
        for temporary in reversed(read_only_temporaries):
            temporary.cleanup()
    if not return_code and not assistant_text and not_ready(runtime, raw_tail):
        return_code = 1  # some versions end as if all went well
    final_data = {
        **event_data, "capacityRetry": {"attempts": attempts, "sameSession": True},
        "externalRuntimeSessionId": external_session_id or (session_id if not use_acp else ""),
    }
    if assistant_text:
        emit_event(
            kind="runtime.model_message",
            message=assistant_text,
            data=final_data,
        )
    elif raw_tail:
        emit_event(
            kind="runtime.output",
            message=_compact(" | ".join(raw_tail), limit=1000),
            status="failed" if return_code else "completed",
            data=final_data,
        )
    emit_event(
        kind="runtime.finished" if return_code == 0 else "runtime.failed",
        message=(
            f"{runtime} headless run completed."
            if return_code == 0
            else failure_line(runtime, return_code, raw_tail)
        ),
        status="completed" if return_code == 0 else "failed",
        data=final_data,
    )
    for temporary in reversed(read_only_temporaries):
        temporary.cleanup()
    return return_code


def main(argv: list[str] | None = None) -> int:
    from .tool_discovery import never_from_this_folder
    never_from_this_folder()
    parser = argparse.ArgumentParser(
        description="Bridge supported external coding-harness output into Neyvia events."
    )
    parser.add_argument("--runtime", required=True, choices=SUPPORTED_EXTERNAL_CLI_RUNTIMES)
    parser.add_argument("--command", required=True)
    prompts = parser.add_mutually_exclusive_group(required=True)
    prompts.add_argument("--prompt")
    prompts.add_argument("--prompt-file", help="A one-shot file with the prompt.")
    parser.add_argument("--model", default="")
    parser.add_argument("--effort", default="")
    parser.add_argument("--mode", default="mission", choices=["chat", "mission"])
    parser.add_argument(
        "--permission-mode",
        default="",
        choices=["", "read-only", "workspace", "full-access"],
        help="Explicit harness permission boundary selected for this turn.",
    )
    parser.add_argument("--session-id", default="")
    parser.add_argument("--resume-session", action="store_true")
    parser.add_argument("--system-prompt-file", default="")
    parser.add_argument("--neyvia-mcp-root", default="")
    parser.add_argument("--neyvia-mcp-session", default="")
    parser.add_argument(
        "--workspace-root",
        default="",
        help="Workspace root used to load .agent_control/harness_profiles.json overlays.",
    )
    parser.add_argument("--project-root", default="", help="The project itself, when the workspace root is a copy of it.")
    parser.add_argument(
        "--harness-profile",
        default="",
        help="Optional harness profile id (API key / OpenAI-compatible proxy / local proxy).",
    )
    args = parser.parse_args(argv)
    return run_external_cli(
        runtime=args.runtime,
        command=args.command,
        prompt=tool_discovery.read_prompt_file(args.prompt_file) if args.prompt_file else args.prompt,
        model=args.model,
        effort=args.effort,
        mode=args.mode,
        permission_mode=args.permission_mode,
        session_id=args.session_id,
        resume_session=args.resume_session,
        workspace_root=args.workspace_root,
        project_root=args.project_root,
        harness_profile=args.harness_profile,
        system_prompt_file=args.system_prompt_file,
        neyvia_mcp_root=args.neyvia_mcp_root,
        neyvia_mcp_session=args.neyvia_mcp_session,
    )


if __name__ == "__main__":
    raise SystemExit(main())

