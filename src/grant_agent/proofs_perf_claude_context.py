"""Claude context contract and component accounting; provider usage stays separate."""
from __future__ import annotations

import importlib.util
import json
import os
from pathlib import Path
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[2]
CONTRACT = "perf.claude-context.discovery"


def _load(path, name):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def measure(scratch, backend, plugin=None):
    """Account for real MCP wire responses and rendered source components."""
    import tiktoken
    from .claude_code_host import _static_section
    from .cl.protocol import primer_context
    from .neyvia_intent_plan import turn_note, claude_context_note
    from .paul_manual import brief
    plugin = Path(plugin or ROOT / "plugins/neyvia")
    core = _load(plugin / "core/mcp/neyvia_mcp.py", "perf_mcp_measure")
    server = core.Server(core.Backend(backend))
    initialize = server.handle({"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}})
    if "error" in initialize:
        raise RuntimeError(initialize)
    tools = server.handle({"id": 2, "method": "tools/list", "params": {}})["result"]["tools"]
    encoding = tiktoken.get_encoding("o200k_base")
    count = lambda value: len(encoding.encode(value if isinstance(value, str) else json.dumps(value, ensure_ascii=False)))
    skills = []
    for path in sorted((plugin / "skills").glob("*/SKILL.md")):
        source = path.read_text(encoding="utf-8")
        front = source.split("---", 2)[1]
        if "disable-model-invocation: true" not in front:
            skills.append(front.strip())
    components = {
        "fallback_primer_and_layer_index": primer_context(),
        "claude_fallback_context": claude_context_note(),
        "native_mod_static_section": _static_section(),
        "multi_ask_intent_and_paul_note": turn_note("TaskCreate, TaskUpdate"),
        "paul_manual_within_intent_note": brief(level=1),
        "mcp_initialize_instructions": initialize["result"].get("instructions", ""),
        "mcp_tools_list": tools,
        "advertised_plugin_skills": "\n".join(skills),
    }
    result = {"backend": backend, "tokenizer": "o200k_base (component estimates, not provider usage)",
              "components": {key: {"tokens": count(value), "characters": len(value) if isinstance(value, str) else len(json.dumps(value))}
                             for key, value in components.items()},
              "listedTools": len(tools), "catalogTools": len(server.catalog), "advertisedSkills": len(skills),
              "plainTurn": {"designCoach": 0, "judgeMessagesAtStart": 0,
                            "memory": "fresh preview: no recalled records", "liveBoardAndFeed": "fresh preview: no other project chats"}}
    destination = Path(scratch).resolve()
    if not destination.is_relative_to(Path(tempfile.gettempdir()).resolve()):
        raise ValueError("measurement writes require the disposable temp root")
    return result


def self_check(scratch=None):
    """Exercise production discovery, including explicit full-catalog compatibility."""
    from .claude_code_host import CORE, _static_section
    from .neyvia_intent_plan import claude_turn_args, codex_thread_params
    builder = _load(ROOT / "scripts/build_claude_plugin_skills.py", "perf_skill_builder")
    core = _load(ROOT / "plugins/neyvia-core/mcp/neyvia_mcp.py", "perf_mcp_contract")
    claude = _load(ROOT / "plugins/neyvia/mcp/neyvia_mcp.py", "perf_claude_policy")
    def require(value, why):
        if not value:
            raise AssertionError(why)
    from .claude_code_host import route_policy
    require(claude.POLICY == route_policy() and "neyvia.judge.contracts" in claude.POLICY["tools"],
            "the Claude wrapper lost its reviewed routes to the generic pack policy")
    advertised = []
    for name in builder.skill_names():
        rendered = builder.render(name)
        if "disable-model-invocation: true" not in rendered.split("---", 2)[1]:
            advertised.append(name)
        require("## Manuals" in rendered and '"do": "manual"' in rendered, "manuals disappeared: " + name)
    require(advertised == ["neyvia"], "only discovery belongs in the automatic skill menu")
    from .tool_doors import tool_names
    doors = [name.removeprefix("neyvia.") for name in tool_names()]
    require(set(CORE) == {*doors, "cl", "tools.search", "tools.describe", "tools.call"}, "native discovery is incomplete or unbounded")
    require(len(_static_section()) < 6000 and "help(" in _static_section(), "static context must defer the layer catalog")
    token_cases = _token_publish_cases(scratch)
    plain = claude_turn_args("What is 2 plus 2?")[3]
    multi = claude_turn_args("Check the build? Also rename the button.")[3]
    from .paul_manual import HEADER, home
    personal = home() != "intent"  # the owner's own manual is on this PC; a public copy has none and points at none
    require(len(plain) < 3000 and (home() in multi) == personal and HEADER not in multi,
            "Claude fallback or multi-ask instructions still eagerly load the manual")
    require((HEADER in codex_thread_params()["developerInstructions"]) == personal, "Codex context changed outside the lane")
    rows = [{"name": "neyvia." + name, "neyviaName": "neyvia." + name, "description": name,
             "inputSchema": {"type": "object", "properties": {}}, **extra}
            for name, extra in (("find", {"door": 2, "mutability": "read"}), ("look", {"door": 1, "mutability": "read"}),
                                ("run", {"door": 3}), ("cl", {}), ("manual.load", {}), ("work.list", {}))]
    class Peer:
        def request(self, path, body=None, timeout=90):
            require(path.endswith("/catalog"), "compact initialization loaded the full primer")
            return {"ok": True, "data": {"tools": rows}}
    server = core.Server(Peer())
    previous = os.environ.pop("NEYVIA_MCP_COMPACT", None)
    try:
        initialized = server.handle({"id": 1, "method": "initialize", "params": {}})
        require("error" not in initialized, "compact initialization failed")
        tools = server.handle({"id": 2, "method": "tools/list", "params": {}})["result"]["tools"]
        require([row["name"] for row in tools] == ["look", "find", "run", "cl", "tools_search", "tools_describe", "tools_call"]
                and "neyvia.manual.load" in server.catalog, "the doors do not come first, or discovery lost the full catalog")
        by_name = {row["name"]: row for row in tools}
        require(all(by_name[name].get("annotations", {}).get("readOnlyHint") is True
                    for name in ("look", "find", "tools_search", "tools_describe")), "discovery lost its read-only metadata")
        require(all(not by_name[name].get("annotations", {}).get("readOnlyHint")
                    for name in ("run", "cl", "tools_call")), "action entry points were mislabeled read-only")
        require(not server.call("tools_describe", {"name": "neyvia.manual.load"}).get("isError"),
                "a deferred schema cannot be described")
        require(server.call("tools_call", {"tool": "neyvia.missing", "arguments": {}}).get("isError"),
                "an unknown action must fail closed")
        require(server.call("tools_call", {"tool": "neyvia.manual.load", "arguments": []}).get("isError"),
                "invalid arguments must fail before dispatch")
        os.environ["NEYVIA_MCP_COMPACT"] = "0"
        require(len(server.handle({"id": 3, "method": "tools/list", "params": {}})["result"]["tools"]) == 7,
                "explicit full catalog no longer works")
        require(len(server.tools()) == 7, "programmatic parity inspection lost full catalog access")
    finally:
        if previous is None:
            os.environ.pop("NEYVIA_MCP_COMPACT", None)
        else:
            os.environ["NEYVIA_MCP_COMPACT"] = previous
    return {"ok": True, "contracts": [CONTRACT], "cases": [{"id": CONTRACT, "ok": True,
            "contracts": [CONTRACT], "observed": {"automaticSkills": advertised, "coreTools": len(tools),
            "fullCatalogRetained": len(server.catalog), "deferredSchemaDescribed": True,
            "unknownCallRejected": True, "invalidArgumentsRejected": True, "tokenPublishing": token_cases}}],
            "boundary": "renderers and discovery; provider savings require real preview usage receipts"}


def _token_publish_cases(scratch):
    """Run the actual publisher against an isolated home and app state."""
    from unittest.mock import patch
    from . import claude_code_host as host
    base = Path(scratch or tempfile.mkdtemp(prefix="perf-claude-token-")).resolve()
    if not base.is_relative_to(Path(tempfile.gettempdir()).resolve()):
        raise ValueError("token publishing proof needs a disposable temp root")
    work = Path(tempfile.mkdtemp(prefix="token-publish-", dir=base)).resolve()
    home, app, foreign = (work / name for name in ("home", "app", "foreign"))
    shared = home / ".neyvia" / "claude-mod.json"
    assert shared.resolve().is_relative_to(work)
    shared.parent.mkdir(parents=True)
    original = b'{"backend":"http://127.0.0.1:47881","token":"keeper"}'
    shared.write_bytes(original)
    controlled = {key: value for key, value in os.environ.items()
                  if not key.startswith(("NEYVIA_", "FLUXIO_", "NX_"))}
    observed = {}
    with patch.dict(os.environ, controlled, clear=True), patch.object(Path, "home", return_value=home), patch.object(host, "APP_ROOT", app):
        for label, root, backend, explicit, assigned in [
            ("preview", app, "http://127.0.0.1:48297", None, None),
            ("explicit-shared-preview", foreign, "http://127.0.0.1:48297", shared, None),
            ("assigned-preview", app, "http://127.0.0.1:47881", None, "48297"),
        ]:
            os.environ["NEYVIA_UI_BACKEND_URL"] = backend
            for key, value in ((host.TOKEN_FILE_ENV, explicit), ("NEYVIA_ASSIGNED_PORTS", assigned)):
                if value is None:
                    os.environ.pop(key, None)
                else:
                    os.environ[key] = str(value)
            assert host.publish_adhoc_token(root) is None, label
            assert shared.read_bytes() == original and not host.secret_path(root).exists(), label
            observed[label] = "refused before writing token or secret"
        os.environ.pop("NEYVIA_ASSIGNED_PORTS", None)
        os.environ["NEYVIA_UI_BACKEND_URL"] = "http://127.0.0.1:48297"
        explicit = work / "preview-token.json"
        os.environ[host.TOKEN_FILE_ENV] = str(explicit)
        assert host.publish_adhoc_token(foreign) == explicit
        assert json.loads(explicit.read_text())["backend"] == "http://127.0.0.1:48297"
        assert shared.read_bytes() == original
        observed["explicit-preview-file"] = "written; shared file preserved"
        os.environ.pop(host.TOKEN_FILE_ENV)
        os.environ["NEYVIA_UI_BACKEND_URL"] = "http://127.0.0.1:47881"
        # The live release: code in .agent_control/releases/<id> (APP_ROOT), state root elsewhere.
        assert host.publish_adhoc_token(foreign) == shared
        saved = json.loads(shared.read_text())
        assert saved["backend"] == "http://127.0.0.1:47881" and host.verify(foreign, saved["token"]) == host.ADHOC
        observed["live-release-state-root"] = "written and signature verified in isolated home"
        # The Mac app serves on its own fixed port. A preview it starts inherits its environment, a Windows PC does not.
        mac = {"NEYVIA_PRIVATE_MAC": "1", "NEYVIA_PC_SERVICE_PORT": "47926", "NEYVIA_UI_BACKEND_URL": host.MAC_APP_BACKEND}
        for label, platform, changes, written in [
            ("mac-app", "darwin", {}, True),
            ("mac-app-preview", "darwin", {"NEYVIA_PC_SERVICE_PORT": "48297", "NEYVIA_UI_BACKEND_URL": "http://127.0.0.1:48297"}, False),
            ("mac-assigned-preview", "darwin", {"NEYVIA_ASSIGNED_PORTS": "48297"}, False),
            ("mac-port-without-the-app", "darwin", {"NEYVIA_PRIVATE_MAC": "0"}, False),
            ("mac-port-elsewhere", "win32", {}, False),
        ]:
            shared.write_bytes(original)
            with patch.dict(os.environ, {**mac, **changes}), patch.object(host.sys, "platform", platform):
                assert host.publish_adhoc_token(foreign) == (shared if written else None), label
            saved = json.loads(shared.read_text())
            assert saved["backend"] == (host.MAC_APP_BACKEND if written else "http://127.0.0.1:47881"), label
            assert not written or host.verify(foreign, saved["token"]) == host.ADHOC, label
            observed[label] = "written" if written else "refused; shared file preserved"
    return observed


if __name__ == "__main__":
    if len(sys.argv) > 2 and sys.argv[1] == "--measure":
        print(json.dumps(measure(sys.argv[2], sys.argv[3], sys.argv[4] if len(sys.argv) > 4 else None), indent=2))
    else:
        print(json.dumps(self_check(sys.argv[1] if len(sys.argv) > 1 else None), indent=2))
