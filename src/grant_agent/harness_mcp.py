"""Transient Neyvia MCP mounts for supervised catalog CLIs; read-only, except where the main chat's own mode says more.

The host owns admission and credential issuance. This module only translates
the existing stdio descriptor and writes inside a host-created execution copy.
It never reads a bearer, changes a user's CLI configuration, or grants authority.
Claude Code and OpenCode take the descriptor beside the run (``main_chat_server``), so nothing is written in a project.
"""
from __future__ import annotations

import json
import shutil
import tempfile
from contextlib import contextmanager
from pathlib import Path

SUPPORTED_RUNTIMES = frozenset({"grok-build", "kimi-code", "pi", "deepseek-harness", "gptme"})
ACP_ONLY = {"prime-agent": "Prime Agent requires session/new.mcpServers over ACP; its print adapter has no transient MCP flag."}
_PROJECT_CONFIGS = (".grok", ".pi", ".kimi-code", ".mcp.json", ".claude", ".claude.json", ".cursor", "gptme.toml")


def _link(path: Path) -> bool:
    return path.is_symlink() or bool(getattr(path, "is_junction", lambda: False)())


def _execution_copy(path: Path, original: Path) -> Path:
    """Accept only the existing read-only launcher directory shapes."""
    path = path.absolute()
    if not path.is_dir() or path.resolve() == original.resolve():
        raise ValueError("MCP mounts require a separate host-owned read-only execution copy.")
    ancestors = (path, *path.parents)
    if any(_link(item) for item in ancestors):
        raise ValueError("MCP execution copies may not pass through links or junctions.")
    managed = any(item.name.startswith("neyvia-readonly-")
                  and item.parent.name == "read_only_workspaces"
                  and item.parent.parent.name == ".agent_control" for item in ancestors)
    temporary = Path(tempfile.gettempdir()).resolve()
    managed = managed or any(item.parent.resolve() == temporary
                             and item.name.startswith(("neyvia-kimi-workspace-", "neyvia-harness-workspace-"))
                             for item in ancestors)
    if not managed:
        raise ValueError("MCP mounts may write only into Neyvia's temporary execution directories.")
    return path.resolve()


def _kimi_home(env: dict[str, str]) -> Path:
    home = Path(env.get("KIMI_CODE_HOME") or "").absolute()
    if (not home.is_dir() or _link(home)
            or home.parent.resolve() != Path(tempfile.gettempdir()).resolve()
            or not home.name.startswith("neyvia-kimi-home-")):
        raise ValueError("Kimi MCP requires the launcher's existing isolated Kimi home.")
    return home.resolve()


def server_descriptor(root: Path, child_env: dict[str, str], session_id: str, permission_mode: str = "read-only") -> dict:
    """Reuse Codex's exact gateway, including the host-delivered binding channel."""
    if (not session_id or not child_env.get("NEYVIA_AGENT_BINDING_FILE")
            or child_env.get("NEYVIA_AGENT_BINDING_REQUIRED") != "1"):
        raise ValueError("Neyvia harness tools require this admitted turn's host binding.")
    from .neyvia_agent import _codex_neyvia_mcp_args

    read_only = permission_mode == "read-only"
    arguments = _codex_neyvia_mcp_args(Path(root).resolve(), read_only=read_only,
                                      permission_mode=permission_mode, session_id=session_id)
    spec = _neyvia_entry(arguments, child_env)
    if not spec.get("command") or read_only and "--read-only" not in spec.get("args", []):
        raise ValueError("The shared read-only Neyvia stdio descriptor is incomplete.")
    # Only paths travel in this descriptor; the gateway validates the bearer.
    for key in ("NEYVIA_AGENT_BINDING_FILE", "NEYVIA_AGENT_BINDING_REQUIRED"):
        spec["env"][key] = child_env[key]
    return spec


def _neyvia_entry(arguments: list[str], child_env: dict[str, str]) -> dict:
    spec = {"env": {}}
    prefix = "mcp_servers.neyvia."
    for flag, value in zip(arguments[::2], arguments[1::2]):
        if flag != "--config" or not value.startswith(prefix):
            continue
        name, encoded = value[len(prefix):].split("=", 1)
        if name in {"command", "args", "startup_timeout_sec", "tool_timeout_sec"}:
            spec[name] = json.loads(encoded)
        elif name.startswith("env."):
            key = name[4:]
            # The bootstrap's code path comes from its owning module. The
            # parent's PYTHONPATH can contain extra plugin entries or another
            # checkout and must not replace that exact source descriptor.
            spec["env"][key] = str(json.loads(encoded) if key == "PYTHONPATH" else child_env.get(key, json.loads(encoded)))
    return spec


def acp_server(root: Path, child_env: dict[str, str], session_id: str) -> dict:
    """Prime/Grok/Kimi ACP session/new wire shape; does not launch a client."""
    spec = server_descriptor(root, child_env, session_id)
    # Grok's published MCP validator rejects dots. Keep dispatch canonical;
    # this owning bootstrap changes only names on the MCP wire.
    spec["args"][1] = str(Path(__file__).with_name("harness_mcp_stdio.py"))
    return {"name": "neyvia", "command": spec["command"], "args": spec["args"],
            "env": [{"name": key, "value": value} for key, value in spec["env"].items()]}


def main_chat_server(root: Path, child_env: dict[str, str], session_id: str, permission_mode: str) -> dict:
    """{command, args, env}: this turn's Neyvia tools for a program that takes a server beside its run. ``permission_mode``
    is the one the person chose for the chat; the host's binding for this turn decides what it may do, as for Neyvia's own agent."""
    spec = server_descriptor(root, child_env, session_id, permission_mode)
    spec["args"][1] = str(Path(__file__).with_name("harness_mcp_stdio.py"))  # names without dots, as in acp_server
    return {key: spec[key] for key in ("command", "args", "env")}


@contextmanager
def mount_claude(child_env: dict[str, str], *, root: Path, session_id: str, permission_mode: str):
    """Yield (extra Claude Code arguments, copied environment): the server file lies in a folder of its own until the run ends."""
    server = main_chat_server(root, child_env, session_id, permission_mode)
    with tempfile.TemporaryDirectory(prefix="neyvia-mcp-") as temporary:
        path = Path(temporary) / "neyvia.json"
        path.write_text(json.dumps({"mcpServers": {"neyvia": {"type": "stdio", **server}}}), encoding="utf-8")
        yield ["--mcp-config", str(path)], {"MCP_TIMEOUT": "120000", "MCP_TOOL_TIMEOUT": "600000", **child_env}


def _remove_owned(path: Path, boundary: Path) -> None:
    # Never recursively operate on a computed Windows path before checking
    # its lexical containment and link identity. rmtree does not follow links.
    if path.parent.resolve() != boundary.absolute():
        raise ValueError("MCP cleanup escaped its owned directory.")
    if _link(path):
        path.unlink()
    elif path.is_dir():
        shutil.rmtree(path)
    elif path.exists():
        path.unlink()


@contextmanager
def _mount_spec(runtime: str, workspace: Path, env: dict[str, str], spec: dict):
    """Serialize a host descriptor; separate from admission for pure CL checks."""
    with tempfile.TemporaryDirectory(prefix="neyvia-mcp-", dir=workspace.parent) as temporary:
        retained = Path(temporary)
        saved = []
        generated = []
        try:
            # Even a read-only mirror must not activate copied project MCPs,
            # hooks or extensions when the host trusts its generated server.
            for name in _PROJECT_CONFIGS:
                source = workspace / name
                if source.exists() or _link(source):
                    if _link(source):
                        raise ValueError("An inherited project MCP configuration is a link.")
                    source.rename(retained / name)
                    saved.append(name)
            result_env = dict(env)
            standard = {key: spec[key] for key in ("command", "args", "env")}
            standard["cwd"] = str(workspace)
            if runtime == "acp":
                extra = []  # session/new supplies the descriptor directly.
            elif runtime == "grok-build":
                directory = workspace / ".grok"
                directory.mkdir()
                generated.append((directory, workspace))
                lines = ["[mcp_servers.neyvia]", *(
                    key + " = " + json.dumps(spec[key], ensure_ascii=True)
                    for key in ("command", "args")), "enabled = true",
                    "startup_timeout_sec = " + str(spec.get("startup_timeout_sec", 120)),
                    "tool_timeout_sec = " + str(spec.get("tool_timeout_sec", 600)),
                    "[mcp_servers.neyvia.env]"]
                lines.extend(json.dumps(key) + " = " + json.dumps(value, ensure_ascii=True)
                             for key, value in spec["env"].items())
                (directory / "config.toml").write_text("\n".join(lines) + "\n", encoding="utf-8")
                extra = ["--trust", "--permission-mode", "dontAsk", "--allow", "MCPTool(neyvia__*)"]
            elif runtime == "kimi-code":
                home = _kimi_home(env)
                target = home / "mcp.json"
                if target.exists() or _link(target):
                    if _link(target):
                        raise ValueError("The isolated Kimi MCP configuration is a link.")
                    target.rename(retained / "kimi-home-mcp.json")
                generated.append((target, home))
                standard.update(enabled=True, startupTimeoutMs=120000, toolTimeoutMs=600000)
                target.write_text(json.dumps({"mcpServers": {"neyvia": standard}}, indent=2), encoding="utf-8")
                result_env["KIMI_CODE_TRUST_WORKSPACE"] = "1"
                extra = []
            elif runtime == "pi":
                standard.update(exposure="direct", timeout=600)
                extension = retained / "neyvia-mcp.mjs"
                extension.write_text("export default (pi) => pi.registerMcpServer(\"neyvia\", "
                                     + json.dumps(standard, ensure_ascii=True) + ");\n", encoding="utf-8")
                extra = ["--extension", str(extension)]
            elif runtime == "gptme":
                target = workspace / "gptme.toml"
                generated.append((target, workspace))
                lines = ["[mcp]", "enabled = true", "auto_start = true", "[[mcp.servers]]", 'name = "neyvia"',
                         "command = " + json.dumps(spec["command"]), "args = " + json.dumps(spec["args"]),
                         "[mcp.servers.env]"]
                lines.extend(json.dumps(key) + " = " + json.dumps(value, ensure_ascii=True) for key, value in spec["env"].items())
                target.write_text("\n".join(lines) + "\n", encoding="utf-8")
                extra = []
            else:  # JSON is valid YAML; no additional YAML dependency or templating.
                overlay = retained / "neyvia-mcp.yml"
                config = {**standard, "serverName": "neyvia", "transport": "stdio",
                          "startupTimeoutMs": 120000, "toolCallTimeoutMs": 600000,
                          "failOnStartupError": True}
                overlay.write_text(json.dumps([{"id": "neyvia-scoped-mcp",
                    "name": "@deepseek-ai/dsh-mcp-client", "config": config}], indent=2), encoding="utf-8")
                extra = ["--patch", str(overlay)]
            yield extra, result_env
        finally:
            for path, boundary in reversed(generated):
                _remove_owned(path, boundary)
            if (retained / "kimi-home-mcp.json").exists():
                (retained / "kimi-home-mcp.json").rename(_kimi_home(env) / "mcp.json")
            for name in reversed(saved):
                target = workspace / name
                if target.exists() or _link(target):
                    _remove_owned(target, workspace)
                (retained / name).rename(target)


@contextmanager
def mount_acp(child_workspace: Path, child_env: dict[str, str], *, root: Path, session_id: str):
    """Quarantine inherited project integrations; supply only this run's MCP."""
    workspace = _execution_copy(Path(child_workspace), Path(root))
    spec = server_descriptor(Path(root), child_env, session_id)
    with _mount_spec("acp", workspace, child_env, spec) as (_, scoped):
        yield [acp_server(Path(root), scoped, session_id)], scoped


@contextmanager
def mount(runtime: str, child_workspace: Path, child_env: dict[str, str], *, root: Path, session_id: str):
    """Yield (extra CLI arguments, copied environment) for a scoped read-only run.

    Grok/Pi flags go before a final ``--`` prompt delimiter. DSH ``--patch``
    goes before its headless app arguments. Caller keeps the context alive
    until the CLI and its MCP children have exited, including capacity retries.
    """
    if runtime not in SUPPORTED_RUNTIMES:
        raise ValueError(ACP_ONLY.get(runtime, f"No transient Neyvia MCP adapter for {runtime}."))
    workspace = _execution_copy(Path(child_workspace), Path(root))
    spec = server_descriptor(Path(root), child_env, session_id)
    with _mount_spec(runtime, workspace, child_env, spec) as mounted:
        yield mounted


def self_check(scratch=None) -> dict:
    """Pure configuration/containment/cleanup checks; no model or bearer issued."""
    import tomllib

    parent = Path(scratch if scratch is not None else tempfile.gettempdir()).resolve()  # on a Mac behind a link
    parent.mkdir(parents=True, exist_ok=True)
    fixtures = parent / ".agent_control" / "read_only_workspaces"
    fixtures.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="neyvia-readonly-", dir=fixtures) as temporary:
        workspace = Path(temporary) / "workspace"
        workspace.mkdir()
        original = Path(temporary) / "original"
        original.mkdir()
        assert _execution_copy(workspace, original) == workspace.resolve()
        try:
            _execution_copy(original, original)
        except ValueError:
            pass
        else:
            raise AssertionError("A source workspace accepted an MCP mount")
        spec = {"command": "fixture-python", "args": ["-B", "fixture-bootstrap", "--read-only"],
                "env": {"FIXTURE": "schema only"}, "startup_timeout_sec": 120, "tool_timeout_sec": 600}
        encoded = []
        for key in ("command", "args", "startup_timeout_sec", "tool_timeout_sec"):
            encoded.extend(["--config", "mcp_servers.neyvia." + key + "=" + json.dumps(spec[key])])
        encoded.extend(["--config", 'mcp_servers.neyvia.env.FIXTURE="schema only"',
                        "--config", 'mcp_servers.unrelated.command="must-not-mount"'])
        assert _neyvia_entry(encoded, {}) == spec, "An unrelated MCP server escaped descriptor filtering"
        foreign = workspace / ".grok"
        foreign.mkdir()
        (foreign / "config.toml").write_text("inherited = true\n", encoding="utf-8")
        with _mount_spec("acp", workspace, {}, spec) as (extra, _):
            assert extra == [] and not foreign.exists()
        assert (foreign / "config.toml").read_text(encoding="utf-8") == "inherited = true\n"
        with tempfile.TemporaryDirectory(prefix="neyvia-kimi-home-") as kimi_home:
            env = {"KIMI_CODE_HOME": kimi_home}
            for runtime in sorted(SUPPORTED_RUNTIMES):
                with _mount_spec(runtime, workspace, env, spec) as (extra, scoped):
                    assert not (foreign / "config.toml").exists() or runtime == "grok-build"
                    if runtime == "grok-build":
                        doc = tomllib.loads((foreign / "config.toml").read_text(encoding="utf-8"))
                        assert set(doc["mcp_servers"]) == {"neyvia"}
                    elif runtime == "kimi-code":
                        doc = json.loads((Path(kimi_home) / "mcp.json").read_text(encoding="utf-8"))
                        assert set(doc["mcpServers"]) == {"neyvia"} and scoped["KIMI_CODE_TRUST_WORKSPACE"] == "1"
                    elif runtime == "pi":
                        assert "registerMcpServer" in Path(extra[1]).read_text(encoding="utf-8")
                    elif runtime == "gptme":
                        doc = tomllib.loads((workspace / "gptme.toml").read_text(encoding="utf-8"))
                        assert doc["mcp"]["enabled"] and doc["mcp"]["servers"][0]["name"] == "neyvia"
                    else:
                        assert json.loads(Path(extra[1]).read_text(encoding="utf-8"))[0]["config"]["transport"] == "stdio"
                assert (foreign / "config.toml").read_text(encoding="utf-8") == "inherited = true\n"
                assert not (Path(kimi_home) / "mcp.json").exists()
    return {"ok": True, "runtimes": sorted(SUPPORTED_RUNTIMES), "containment": "source root refused",
            "cleanup": "inherited configuration restored; generated mounts removed", "liveAuthorityOrModelProven": False}
