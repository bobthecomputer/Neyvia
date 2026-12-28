"""T6 (15 Oct) harness contracts: fading ledger and history (OptMem), line-anchored edits (oh-my-pi) and the
persistent Python kernel (Prime Agent). Cases run against disposable scratch roots; the kernel case starts a real
kernel process in the scratch root and stops it."""
from __future__ import annotations

import json
from pathlib import Path
import uuid


def require(condition, message):
    if not condition:
        raise AssertionError(message)


def ledger(root):
    from .fading_memory import FOLDED, FadingLedger
    book = FadingLedger(root / "ledger", wake_lines=12)
    for n in range(40):
        book.note(f"note {n}: step {n} touched file{n}.py")
    require(book.count == 40, "40 notes recorded")
    packet = book.wake()
    require(len(packet["lines"]) <= 12, "wake stays within the line budget")
    require(packet["lines"][-1].endswith("note 39: step 39 touched file39.py"), "the newest note is verbatim")
    require(packet["folded"] >= 1 and any(FOLDED in line for line in packet["lines"]), "old blocks fold and carry the fold mark")
    first_block = packet["lines"][0].split(" ", 1)[0].lstrip("#")
    zoomed = book.zoom(first_block)
    require(len(zoomed["lines"]) >= 2, "zoom expands a folded block to its material")
    book.nap(first_block, "early notes: files 0-15 touched")
    require(any("early notes: files 0-15 touched" in line for line in book.wake()["lines"]), "a nap summary replaces the fold in wake")
    recalled = book.recall("file27")
    require(recalled["matches"] == 1, "recall finds a note by pattern")
    return {"notes": book.count, "wakeLines": len(packet["lines"]), "folded": packet["folded"], "zoomed": len(zoomed["lines"])}


def history(root):
    from .fading_history import FadingHistory, PACKET_HEADER
    items = [{"role": "user", "content": "Make the tour page readable"}]
    for n in range(30):
        items.append({"role": "assistant", "type": "message", "content": f"Step {n}: looking at file{n}.html"})
        items.append({"type": "function_call", "name": "workspace.read", "call_id": f"c{n}", "arguments": json.dumps({"path": f"file{n}.html"})})
        items.append({"type": "function_call_output", "call_id": f"c{n}", "output": json.dumps({"ok": True, "content": "x" * 400})})
    items.append({"role": "user", "content": "Now fix the orange badge"})
    for n in range(30, 36):
        items.append({"role": "assistant", "type": "message", "content": f"Step {n}: editing"})
    measure = lambda records: sum(len(json.dumps(r)) for r in records)
    faded = FadingHistory(root / "history", session_id="night-test", recent_steps=4, wake_lines=16, measure=measure)
    replayed = faded.replay(items)
    receipt = faded.receipt()
    require(receipt["status"] == "faded" and receipt["faded"] > 0, "a long history fades")
    require(measure(replayed) < measure(items) * 0.5, "the replay is less than half the full history")
    require(replayed[0]["role"] == "user" and replayed[0]["content"].startswith(PACKET_HEADER.split("{")[0]), "the wake packet leads")
    packet = replayed[0]["content"].split("\n[What the person asked for earlier", 1)[0]  # their own words have a budget of their own
    require(len(packet.splitlines()) <= 17, "the packet respects the line budget")
    require(any(r.get("content") == "Now fix the orange badge" for r in replayed), "the latest user request stays verbatim")
    require(replayed[-1] is items[-1], "the newest records are verbatim")
    step = faded.zoom(step=3)
    require(step["start"] < step["end"] and "file" in json.dumps(step["records"]), "zoom returns the elided step's records")
    again = faded.replay(items)
    require(len(again) == len(replayed), "replay is deterministic for the same history")
    return {"sourceRecords": len(items), "replayRecords": len(replayed), "faded": receipt["faded"], "packetLines": receipt["packetLines"]}


def history_recovery(root):
    """Details past the old zoom clipping (a compiler diagnostic after character 4000 of a tool result) stay recoverable."""
    from .fading_history import FadingHistory, ZOOM_CHARS
    diagnostic = "error[E0412]: cannot find type `Widget` in this scope"
    long_output = json.dumps({"ok": False, "stdout": "warning: unused import\n" * 220, "stderr": "x" * 4200 + diagnostic + "\n" + "y" * 9000})
    require(long_output.index(diagnostic) > 4000, "the fixture puts the diagnostic past the old 4000-character clip")
    items = [{"role": "user", "content": "Build the plugin"}]
    for n in range(30):
        items.append({"type": "function_call", "name": "shell.run", "call_id": f"c{n}", "arguments": json.dumps({"command": f"cargo build --step {n}"})})
        items.append({"type": "function_call_output", "call_id": f"c{n}", "output": long_output if n == 2 else json.dumps({"ok": True, "stdout": "ok"})})
    items.append({"role": "user", "content": "Fix it"})
    for n in range(30, 34):
        items.append({"role": "assistant", "type": "message", "content": f"Step {n}"})
    faded = FadingHistory(root / "history", session_id="night-test-recovery", recent_steps=4, wake_lines=16)
    faded.replay(items)
    require(faded.receipt()["status"] == "faded", "the long build history fades")
    hits = faded.recall("E0412")
    require(hits["matches"] >= 1 and hits["records"] and hits["records"][0]["kind"] == "tool_result"
            and hits["records"][0]["offset"] > 4000 and diagnostic in hits["records"][0]["snippet"],
            "recall finds the diagnostic inside a full tool result with its offset")
    hit = hits["records"][0]
    page = faded.zoom(step=hit["step"], offset=hit["offset"] - 50, chars=400)
    shown = [row for row in page["records"] if row.get("text")]
    require(page["offset"] == hit["offset"] - 50 and page["nextOffset"] == page["offset"] + 400 and page["totalChars"] > 13000
            and shown and diagnostic in shown[0]["text"] and shown[0]["index"] == hit["record"] and shown[0]["truncated"],
            "zoom pages the original record around the offset")
    first = faded.zoom(step=hit["step"])
    require(first["chars"] == ZOOM_CHARS and first["nextOffset"] == ZOOM_CHARS and first["totalChars"] == page["totalChars"],
            "the first page of a long step is bounded and continues")
    rest, cursor, seen = "", 0, 0
    while cursor is not None:
        chunk = faded.zoom(step=hit["step"], offset=cursor, chars=5000)
        rest += "".join(row.get("text", "") for row in chunk["records"] if row["index"] == hit["record"])
        cursor = chunk["nextOffset"]
        seen += 1
    require(rest == long_output and seen >= 3, "paging through every offset reconstructs the complete original output")
    small = faded.zoom(step=hit["step"] + 1)
    require(small["nextOffset"] is None and all(not row.get("truncated") for row in small["records"]), "a short step fits in one page")
    return {"diagnosticOffset": hit["offset"], "totalChars": page["totalChars"], "pages": seen, "matches": hits["matches"]}


def line_edit(root):
    from .native_tools import NativeToolRegistry
    registry = NativeToolRegistry(root)
    target = root / "page.html"
    target.write_bytes(b"<style>\r\n  .when { color: #f2a33a; }\r\n  .due { color: red; }\r\n</style>\r\n")
    view = registry.call("workspace.read", {"path": "page.html", "numbered": True})["result"]
    require(view["numbered"] and view["header"] == f"[page.html#{view['tag']}]" and view["lineCount"] == 4, "numbered read carries the tag header")
    require("2:  .when { color: #f2a33a; }" in view["content"], "rows are N:text")
    edited = registry.call("workspace.edit", {"path": "page.html", "tag": view["tag"],
                                              "edits": [{"op": "replace", "line": 2, "text": "  .when { color: #9a5300; }"}]})
    require(edited["ok"] and edited["result"]["status"] == "edited" and edited["result"]["beforeTag"] == view["tag"], "edit by line number applies")
    raw = target.read_bytes()
    require(raw.count(b"\r\n") == 4 and b"#9a5300" in raw and b"\n\n" not in raw, "CRLF endings are preserved")
    stale = registry.call("workspace.edit", {"path": "page.html", "tag": view["tag"],
                                             "edits": [{"op": "replace", "line": 2, "text": "  .when { color: blue; }"}]})
    require(not stale["ok"] and view["tag"] in stale["error"] and edited["result"]["tag"] in stale["error"], "a stale tag on a changed line is refused naming both tags")
    require(target.read_bytes() == raw, "a refused edit changes nothing")
    recovered = registry.call("workspace.edit", {"path": "page.html", "tag": view["tag"], "edits": [{"op": "delete", "line": 3}]})
    require(recovered["ok"] and recovered["result"]["warnings"] and b".due" not in target.read_bytes() and b"#9a5300" in target.read_bytes(),
            "a stale tag on unchanged lines is remapped with a warning")
    return {"tagBefore": view["tag"], "tagAfter": edited["result"]["tag"], "staleRefused": True, "staleRemapped": True}


def line_edit_binding(root):
    """Two contents whose 4-hex tags collide (value = 212 / value = 570 both tag 1D46) never pass as unchanged."""
    from .native_tools import NativeToolRegistry
    from .workspace_lines import content_hash, file_tag, observed_records
    registry = NativeToolRegistry(root)
    target = root / "config.py"
    target.write_bytes(b"value = 212\n")
    view = registry.call("workspace.read", {"path": "config.py", "numbered": True})["result"]
    require(file_tag("value = 212\n") == file_tag("value = 570\n") == view["tag"], "the fixture reproduces a 16-bit tag collision")
    records = observed_records(root, "config.py", view["tag"])
    require(len(records) == 1 and records[0]["sha256"] == content_hash("value = 212\n") and records[0]["snapshot"] == "value = 212\n",
            "the numbered read records the full content hash and snapshot under the tag")
    target.write_bytes(b"value = 570\n")  # changed behind the model's back, to content with the same tag
    stale = registry.call("workspace.edit", {"path": "config.py", "tag": view["tag"],
                                             "edits": [{"op": "replace", "line": 1, "text": "value = 999"}]})
    require(not stale["ok"] and "collide" in stale["error"] and target.read_bytes() == b"value = 570\n",
            "a colliding tag is refused as stale (the full hash differs) and changes nothing")
    anchored = registry.call("workspace.edit", {"path": "config.py", "tag": view["tag"],
                                                "edits": [{"op": "insert_after", "line": 1, "text": "other = 1", "anchorText": "value = 212"}]})
    require(not anchored["ok"] and target.read_bytes() == b"value = 570\n",
            "a colliding tag with the anchor text the model saw is refused: that text is no longer in the file")
    fresh = registry.call("workspace.read", {"path": "config.py", "numbered": True})["result"]
    require(fresh["tag"] == view["tag"] and len(observed_records(root, "config.py", view["tag"])) == 2,
            "a second read of the colliding content records a second (tag, hash) pair")
    edited = registry.call("workspace.edit", {"path": "config.py", "tag": fresh["tag"],
                                              "edits": [{"op": "replace", "line": 1, "text": "value = 999"}]})
    require(edited["ok"] and edited["result"]["status"] == "edited" and target.read_bytes() == b"value = 999\n"
            and edited["result"]["sha256After"] == content_hash("value = 999\n"),
            "after re-reading the content on disk the same tag applies, bound to the observed hash")
    return {"tag": view["tag"], "collisionRefused": True, "observedRecords": 2, "editedAfterReread": True}


def kernel(root):
    from .native_access import FULL_ACCESS_MUTATION_TOOLS, WORKSPACE_MUTATION_TOOLS
    from .neyvia_gateway import NeyviaToolGateway
    from .python_kernel import KernelClient
    require("python.kernel" in FULL_ACCESS_MUTATION_TOOLS and "python.kernel" not in WORKSPACE_MUTATION_TOOLS, "python.kernel is a Full-access grant only")
    read_only = NeyviaToolGateway(root, allow_mutations=False, action_scope="chat-a", managed_capabilities=False)
    refused = read_only.call_native("python.kernel", {"code": "1+1"}, action_id="a1")
    require(refused.get("ok") is False and refused.get("status") == "approval_required", "read-only runs cannot start a kernel")
    workspace = NeyviaToolGateway(root, allow_mutations=True, action_scope="chat-a", allowed_mutation_tools=set(WORKSPACE_MUTATION_TOOLS),
                                  permission_mode="workspace", managed_capabilities=False)
    refused = workspace.call_native("python.kernel", {"code": "1+1"}, action_id="a2")
    require(refused.get("ok") is False and refused.get("status") == "approval_required", "workspace runs cannot start a kernel")
    first = KernelClient(root, "chat-a")
    try:
        cell = first.execute("x = 5\nimport asyncio\nawait asyncio.sleep(0)\nprint('hi')\nx * 2", timeout=60)
        require(cell["ok"] and cell["result"] == "10" and cell["stdout"] == "hi\n", "a cell runs with top-level await and shows its tail expression")
        second = KernelClient(root, "chat-a")
        again = second.execute("x + 1", timeout=60)
        require(again["ok"] and again["result"] == "6" and again["kernel"]["pid"] == cell["kernel"]["pid"], "another tool host of the same chat sees the same state")
        failed = second.execute("1/0", timeout=60)
        require(not failed["ok"] and failed["error"]["ename"] == "ZeroDivisionError" and second.execute("x", timeout=60)["result"] == "5", "an error keeps the kernel and its state")
        stuck = second.execute("import time\ntime.sleep(30)", timeout=1)
        require(not stuck["ok"] and stuck["error"]["ename"] == "TimeoutError" and "fresh kernel" in stuck.get("notice", ""), "a blocked cell times out and announces the fresh kernel")
        fresh = second.execute("'x' in dir()", timeout=60)
        require(fresh["ok"] and fresh["result"] == "False" and "restarted" in fresh.get("notice", "").lower(), "the next call gets a fresh kernel and says so")
    finally:
        first.reset()
    require(first.status()["alive"] is False, "reset stops the kernel")
    return {"pid": cell["kernel"]["pid"], "sharedState": True, "timeoutRestart": True}


CASES = (("memory.fading-ledger", ledger), ("memory.fading-history", history), ("memory.fading-history-recovery", history_recovery),
         ("tools-depth.workspace-edit", line_edit), ("tools-depth.workspace-edit-binding", line_edit_binding),
         ("tools-depth.python-kernel", kernel))


def self_check(scratch):
    from .contract_gate import wants
    scratch = Path(scratch)
    cases = []
    for identity, action in CASES:
        if not wants(identity):
            continue
        root = scratch / str(uuid.uuid4())
        root.mkdir(parents=True)
        try:
            observed = action(root)
            cases.append({"id": identity, "contracts": [identity], "ok": True, "observed": observed})
        except Exception as error:
            cases.append({"id": identity, "contracts": [identity], "ok": False, "error": type(error).__name__ + ": " + str(error)})
    return {"ok": bool(cases) and all(case["ok"] for case in cases), "cases": cases,
            "contracts": [identity for case in cases if case["ok"] for identity in case["contracts"]]}


def full_access_scope(root):
    """Full access without a list of its own = every local tool except the deny list; a list that is given stays exact."""
    from .native_access import FULL_ACCESS_DENIED, FULL_ACCESS_MUTATION_TOOLS
    from .neyvia_gateway import NeyviaToolGateway
    from .neyvia_mcp_stdio import CompactNeyviaMCPServer
    full = NeyviaToolGateway(root, allow_mutations=True, action_scope="chat-a", permission_mode="full-access", managed_capabilities=False)
    require("neyvia.notes.write" not in FULL_ACCESS_MUTATION_TOOLS and not full.allowed_mutation_tools & FULL_ACCESS_DENIED,
            "a Full-access gateway holds every local tool outside the deny list")
    made = full.call_native("neyvia.notes.write", {"path": "scope-proof.md", "body": "made"}, action_id="scope-note")
    require(made.get("ok") is True and Path(made["result"]["file"]).is_file(), "an unlisted local tool runs for real under Full access")
    for denied in ("workspace.git.commit", "neyvia.parallel.start"):
        refused = full.call_native(denied, {}, action_id="scope-" + denied)
        require(denied in FULL_ACCESS_DENIED and refused.get("status") == "mutation_outside_contract", denied + " stays outside Full access")
    server = CompactNeyviaMCPServer(root, permission_mode="full-access")
    require(all(name in server.native_mutation_tools for name in ("neyvia.image.open", "neyvia.artifact.open", "neyvia.gamedev.mod_run"))
            and "workspace.git.commit" not in server.native_mutation_tools, "the MCP server reports the same scope as allowed in run")
    narrowed = NeyviaToolGateway(root, allow_mutations=True, allowed_mutation_tools={"terminal.exec", "workspace.write"},
                                 permission_mode="full-access", managed_capabilities=False)
    require(narrowed.allowed_mutation_tools == {"terminal.exec", "workspace.write"}, "a narrowed explicit list is never widened")
    workspace = CompactNeyviaMCPServer(root, permission_mode="workspace")
    require("neyvia.gamedev.mod_run" not in workspace.native_mutation_tools, "workspace mode is unchanged")
    return {"unlistedRan": "neyvia.notes.write", "deniedRefused": 2, "narrowedKept": True}


CASES = CASES + (("tools-depth.full-access-scope", full_access_scope),)


def full_access_autonomy(root):
    """A Full-access agent is told to own the outcome and repair what blocks it (Neyvia's own code too when Danger
    mode is on) instead of holding and asking; read-only roles and narrower modes are not."""
    from dataclasses import replace
    from .neyvia_agent import NeyviaAgentConfig, _role_instructions
    root = Path(root)
    from .neyvia_workspace_tools import danger_mode_command
    base = NeyviaAgentConfig(root=root, session_id="autonomy-proof", control_root=root, permission_mode="full-access", allow_mutations=True)
    def told(config):
        text = _role_instructions(config)
        return "Full access: you own the outcome" in text, "Neyvia's own code included" in text
    danger_mode_command(root, {"enabled": False})
    require(told(base) == (True, False), "a Full-access chat is told to repair what blocks it")
    danger_mode_command(root, {"enabled": True})
    require(told(base) == (True, True), "with Danger mode on, repairs may reach Neyvia's own code")
    require(told(replace(base, permission_mode="workspace")) == (False, False), "a workspace chat is not told to repair tools")
    require(told(replace(base, agent_role="verifier")) == (False, False), "a read-only verifier is not told to repair")
    danger_mode_command(root, {"enabled": False})
    return {"ok": True}


CASES = CASES + (("tools-depth.full-access-autonomy", full_access_autonomy),)
