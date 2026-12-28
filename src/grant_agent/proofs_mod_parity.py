"""CL contract for the actual manual inventory and both Claude transports.

No HTTP GET is needed to discover Neyvia's registry. Runtime acceptance receipts
are separate: only paired stream-json tool_use/tool_result records count.
"""
from __future__ import annotations
import importlib.util
import json
import runpy
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
CONTRACT = "mod.parity.complete"


def registered_names(input_record=None):
    """Describe the real registry in disposable state, never the live service's environment."""
    import os
    import subprocess
    import sys
    import tempfile
    from .subprocess_utils import hidden_windows_subprocess_kwargs
    from .worker_wall import strip_live, mark_walled
    env = strip_live(log=False, credentials=True)
    # Keep installed dependencies reachable after moving the child's user home.
    env["PYTHONPATH"] = os.pathsep.join(path for path in sys.path
                                      if path and Path(path).name.lower() == "site-packages")
    with tempfile.TemporaryDirectory(prefix="neyvia-mod-catalog-") as folder:
        root = Path(folder).resolve()
        mark_walled(root)
        for key in ("HOME", "USERPROFILE", "APPDATA", "LOCALAPPDATA", "TEMP", "TMP"):
            target = (root / key.lower()).resolve()
            if not target.is_relative_to(root):
                raise ValueError("Registry scratch path escaped its root")
            target.mkdir()
            env[key] = str(target)
        code = ("import json, sys; from pathlib import Path; sys.path.insert(0, sys.argv[1]); "
                "from grant_agent.proofs_mod_parity import inventory; "
                "print(json.dumps(sorted(row['name'] for row in inventory(Path(sys.argv[2])))))")
        trace = [str(REPO / "scripts/apply_proof_inputs.py"), str(input_record), str(REPO)] if input_record else []
        result = subprocess.run([sys.executable, "-B", *trace, "-c", code, str(REPO / "src"), str(root)],
                                cwd=root, env=env, capture_output=True, text=True, encoding="utf-8",
                                errors="replace", timeout=120, **hidden_windows_subprocess_kwargs())
        if result.returncode:
            raise ValueError(CONTRACT + ": registry discovery failed: " + result.stderr[-2000:])
        return set(json.loads(result.stdout))


def route_failures(policy=None, *, names=None):
    """Build-time enforcement describes the local registry without service GETs."""
    # Registry construction only describes handlers. Keep its workspace outside
    # source and do not use a root with persisted provider or project authority.
    names = registered_names() if names is None else names
    if policy is None:
        from .claude_code_host import route_policy
        policy = route_policy()
    routes = set(policy["tools"])
    excluded = set(policy["nativeExclusions"])
    return (["Unrouted tool: " + name for name in sorted(names - routes - excluded)] + [
        "Stale route: " + name for name in sorted((routes | excluded) - names)] + [
        "Routed and excluded: " + name for name in sorted(routes & excluded)] + [
        "Exclusion needs a reason: " + name for name, reason in policy["nativeExclusions"].items()
        if not isinstance(reason, str) or not reason.strip()] + [
        "Not native file/terminal access: " + name for name in sorted(excluded)
        if not (name.startswith("workspace.") or name in {"terminal.exec", "python.kernel", "python.kernel.status"})])


def check_routes(root=REPO, input_record=None):
    """The pre-apply check reads frozen manifests, including both Claude copies and every pack."""
    from .intent_brief import extend_policy
    root, names, failures = Path(root), registered_names(input_record), []
    for relative in ("plugins/neyvia-core/parity.json", "plugins/neyvia/core/parity.json", "plugins/neyvia/parity.json"):
        try:
            policy = extend_policy(json.loads((root / relative).read_text(encoding="utf-8")))
            failures.extend(relative + ": " + failure for failure in route_failures(policy, names=names))
        except (OSError, ValueError, KeyError) as exc:
            failures.append(relative + ": " + str(exc))
    from .harness_mods import specs
    for identity in specs():
        relative = "plugins/harness-mods/" + identity + "/parity.json"
        try:
            rows = json.loads((root / relative).read_text(encoding="utf-8"))["tools"]
            for name in sorted(names - rows.keys()):
                failures.append(relative + ": Unrouted tool: " + name)
            for name in sorted(rows.keys() - names):
                failures.append(relative + ": Stale route: " + name)
            for name, row in rows.items():
                field = {"routed": "route", "natively_excluded": "reason", "unavailable": "missingPrerequisite"}.get(row.get("status"))
                if field is None or not row.get(field):
                    failures.append(relative + ": Invalid route disposition: " + name)
        except (OSError, ValueError, KeyError) as exc:
            failures.append(relative + ": " + str(exc))
    return {"ok": not failures, "contract": "mods.release.parity", "registeredTools": len(names), "failures": failures}


def inventory(root):
    from .native_tools import NativeToolRegistry
    return NativeToolRegistry(Path(root)).list_tools(include_schemas=True)


def plugin_module():
    spec = importlib.util.spec_from_file_location("mod_parity_mcp", REPO / "plugins/neyvia/mcp/neyvia_mcp.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def audit(root, *, policy=None):
    from .claude_code_host import route_policy, _tools, mod_name
    policy = route_policy() if policy is None else policy
    rows = inventory(root)
    names = {row["name"] for row in rows}
    routes = set(policy["tools"])
    exclusions = policy["nativeExclusions"]
    failures = []
    for name in sorted(names - routes - exclusions.keys()):
        failures.append("Unrouted registered tool: " + name)
    for name, reason in exclusions.items():
        if not reason.strip() or not (name.startswith("workspace.") or name in {"terminal.exec", "python.kernel", "python.kernel.status"}):
            failures.append("Exclusion is not native file/terminal access: " + name)
    if routes & exclusions.keys():
        failures.append("Tools both routed and excluded")
    if len(routes) != len(policy["tools"]):
        failures.append("Duplicate reviewed routes")
    for name in sorted((routes | exclusions.keys()) - names):
        failures.append("Stale route or exclusion: " + name)
    builder = runpy.run_path(str(REPO / "scripts/build_claude_plugin_skills.py"))
    manuals = builder["inventory"]()
    for skill in builder["skill_names"]():
        path = builder["SKILLS"] / skill / "SKILL.md"
        if not path.is_file() or path.read_text(encoding="utf-8") != builder["render"](skill):
            failures.append("Missing or stale skill: " + skill)
    page = {identity: door for door, rows in builder["families"]().items() for identity, _ in rows}
    manual_rows = []
    for identity, row in sorted(manuals.items()):
        tools = set()
        if row.get("path"):
            tools = set(builder["manual_details"](row)[1])
            for tool in sorted(tools - routes - exclusions.keys()):
                failures.append(identity + " has an unrouted manual action: " + tool)
        manual_rows.append({"family": identity, "page": page.get(identity), "source": row.get("clSource") or row.get("sourceOnly"),
                            "tools": sorted(tools), "referenceOnly": bool(row.get("sourceOnly"))})
    # Compare real discovery code, including currently unavailable tools. Losing
    # a provider must leave its route discoverable with an honest error.
    offered = {row["neyviaName"] for row in _tools(Path(root))}
    missing = routes - offered
    if missing:
        failures.append("Hook catalog omits: " + ", ".join(sorted(missing)))
    plugin = plugin_module()
    if (set(plugin.POLICY["tools"]) != routes or plugin.POLICY["nativeExclusions"] != exclusions
            or plugin.PORTED != frozenset(name.removeprefix("neyvia.") for name in routes)):
        failures.append("MCP and hook route policies differ")
    class LocalCatalog:
        def request(self, path, **kwargs):
            if path != "/api/ui/claude-code/mod/catalog":
                raise ValueError("Unexpected discovery request")
            return {"ok": True, "data": {"tools": _tools(Path(root))}}
    plugin.MOD_OWNS_TOOLS = False
    server = plugin.Server(LocalCatalog())
    mcp_tools = server.tools()
    def public_route(name):
        # The standalone server deliberately consolidates history compatibility
        # names into its chat-bound history.recall/zoom schemas.
        if name in {"neyvia.history.recall", "neyvia.history.zoom"}:
            return name.removeprefix("neyvia.")
        return name.replace("neyvia.memory.history.", "history.", 1)
    if set(server.catalog) != {public_route(name) for name in routes} or {row["name"] for row in mcp_tools} != set(server.names) | {"tools_search", "tools_describe", "tools_call"}:
        failures.append("Standalone MCP discovery loses a reviewed route")
    mapped = [mod_name(name) for name in routes]
    if len(set(mapped)) != len(mapped) or any(plugin.mcp_name(name) != (
            name.replace(".", "_") if name in {"history.recall", "history.zoom"} else mod_name(name)) for name in routes):
        failures.append("MCP/hook name collision or mapping mismatch")
    from jsonschema import Draft202012Validator
    adapted = {row["name"]: row["inputSchema"] for row in mcp_tools}
    for row in rows:
        name = row["name"]
        if name not in routes:
            continue
        original = row["inputSchema"]
        schema = adapted[plugin.mcp_name(public_route(name))]
        if any(key in schema for key in ("allOf", "anyOf", "oneOf")):
            failures.append("Claude rejects root schema combinator: " + name)
        for intersection in original.get("allOf", []):
            for field, constraint in intersection["properties"].items():
                before = Draft202012Validator({"allOf": [original.get("properties", {}).get(field, {}), constraint]})
                after = Draft202012Validator(schema["properties"][field])
                if any(before.is_valid(value) != after.is_valid(value) for value in (None, "", "parity", 0, False, [], {})):
                    failures.append("Schema adaptation changes field validation: " + name + "." + field)
    return {"ok": not failures, "failures": failures, "manuals": manual_rows,
            "registeredTools": len(names), "routedTools": len(routes), "nativeExclusions": exclusions,
            "toolFamilies": sorted({name.rsplit(".", 1)[0] for name in names})}


def self_check(root):
    from .claude_code_host import route_policy
    result = audit(root)
    if not result["ok"]:
        raise ValueError(CONTRACT + ": " + "; ".join(result["failures"]))
    # Falsify the gate with a removed real family route, rather than accepting
    # an implementation-shaped success fixture.
    broken = route_policy()
    broken["tools"].remove("neyvia.notes.list")
    rejection = audit(root, policy=broken)
    if rejection["ok"] or not any("neyvia.notes.list" in failure for failure in rejection["failures"]):
        raise ValueError(CONTRACT + ": a real missing route did not fail")
    from .claude_code_host import _pack
    pack = _pack(Path(root))
    offered = {row["neyviaName"] for row in pack["tools"]}
    expected = set(route_policy()["tools"]) | {"neyvia.tools.search", "neyvia.tools.describe", "neyvia.tools.call"}
    if offered != expected or not pack.get("digest"):
        raise ValueError(CONTRACT + ": static bootstrap pack lost reviewed routes")
    observed = scope_bound_reads(Path(root) / "scope")
    return {"ok": True, "contracts": [CONTRACT], "checks": [{"contract": CONTRACT, "ok": True}],
            "cases": [{"id": "actual-catalog-and-skills", "contracts": [CONTRACT], "ok": True,
                       "observed": {key: result[key] for key in ("registeredTools", "routedTools", "nativeExclusions")}},
                      {"id": "missing-route-refused", "contracts": [CONTRACT], "ok": True},
                      {"id": "static-bootstrap-complete", "contracts": [CONTRACT], "ok": True,
                       "observed": {"tools": len(offered), "digest": pack["digest"]}},
                      {"id": "scope-bound-read-routes", "contracts": [CONTRACT], "ok": True, "observed": observed}],
            "audit": result}


def scope_bound_reads(root):
    """Use real handlers to keep namespace and owner-scope joins working."""
    from types import SimpleNamespace
    from .claude_code_host import call_tool
    from .neyvia_workspace_tools import workspace_for
    root.mkdir(parents=True, exist_ok=True)
    workspace = workspace_for(root, SimpleNamespace(root=root))
    from .connected_sessions.authors import Sender
    # This checks already-authenticated host routing in isolated state, not a
    # provider adapter or external-session admission. Bind the same typed
    # provenance the HTTP boundary supplies after validating a real launch.
    auth = {"username": "parity", "sessionId": "parity-invariant",
            "_neyviaModSender": Sender("agent", "external:claude-code:parity:parity-invariant", "claude-plugin")}
    def call(name, args):
        return call_tool(workspace, root, {"session": "parity-invariant", "tool": name, "args": args}, auth=auth, owner="parity")
    try:
        mismatch = call("intelligence.self_questions", {"workId": "wrong-scope", "arguments": {}})
        bound = mismatch.get("result", {}).get("workId")
        if mismatch.get("ok") is not False or not bound or ":" in bound:
            raise ValueError(CONTRACT + ": work scope is not an authenticated safe identifier")
        actual = call("intelligence.self_questions", {"workId": bound, "arguments": {}})
        ledger = call("memory.ledger.wake", {})
        described = call("neyvia.cl.describe", {"level": 1, "layer": "nightshift-loop"})
        policy = call("neyvia.rsi.policy", {})
        if not all(row.get("ok") for row in (actual, ledger, described, policy)):
            raise ValueError(CONTRACT + ": a scope-bound read route failed: " + json.dumps([actual, ledger, policy], default=str))
        return {"workId": bound, "wrongScopeRefused": True, "nativeLedger": True, "policyReadableAfterCL": True}
    finally:
        workspace.closed.set()


def call_receipts(paths):
    """Parse Claude records; prompt strings and unpaired names never count."""
    receipts = []
    for path in paths:
        uses = {}
        sequence = 0
        searches = []
        for line in Path(path).read_text(encoding="utf-8").splitlines():
            event = json.loads(line)
            sequence += 1
            message = event.get("message") or {}
            for block in message.get("content", []) if isinstance(message.get("content"), list) else []:
                if block.get("type") == "tool_use":
                    uses[block["id"]] = {"name": block["name"], "input": block.get("input", {}), "sequence": sequence}
                elif block.get("type") == "tool_result" and block.get("tool_use_id") in uses:
                    use = uses[block["tool_use_id"]]
                    row = {**use, "toolUseId": block["tool_use_id"], "isError": bool(block.get("is_error")),
                           "content": block.get("content"), "transcript": str(path), "resultSequence": sequence}
                    if use["name"] == "ToolSearch" and not row["isError"]:
                        content = block.get("content") or []
                        row["discoveredTools"] = [item["tool_name"] for item in content
                                                  if isinstance(item, dict) and item.get("type") == "tool_reference"] if isinstance(content, list) else []
                        searches.append(row)
                    else:
                        row["toolSearchBefore"] = any(search["resultSequence"] < use["sequence"]
                                                      and use["name"] in search["discoveredTools"] for search in searches)
                        receipts.append(row)
    return receipts
