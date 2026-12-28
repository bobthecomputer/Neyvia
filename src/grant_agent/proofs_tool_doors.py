"""Contracts for the doors, the tool map and the caller's folder: real calls on a scratch registry, nothing launched."""
from __future__ import annotations

import json
import os
from pathlib import Path

CONTRACTS = ["doors.table", "doors.first-call", "doors.never-wider", "paths.caller-folder", "tools.map", "tools.examples"]


def require(condition, reason):
    if not condition:
        raise ValueError(reason)


def _workspace(root: Path):
    from .native_tools import NativeToolRegistry
    root = Path(root)
    home, caller = root / "neyvia", root / "caller"
    for folder in (home / "src", caller / "shots", caller / "src"):
        folder.mkdir(parents=True, exist_ok=True)
    (caller / "README.md").write_text("caller readme\n", encoding="utf-8")
    (caller / "src/app.py").write_text("def total_price(count):\n    return 12 * count\n", encoding="utf-8")
    (caller / "shots/menu.png").write_bytes(b"not a picture")
    (home / "src/only-here.txt").write_text("in Neyvia's folder\n", encoding="utf-8")
    return NativeToolRegistry(home), home, caller


def doors_table(root):
    """doors.table: every job of every door names a real tool with a worked call that tool accepts; look and find hold
    reading tools only; the whole listing stays small enough to sit in every session."""
    from .tool_doors import OBSERVES, READ_DOORS, SEARCH, described, fit, may_look, problem, table, tool_names
    registry, _, _ = _workspace(root)
    specs = registry._specs
    jobs = 0
    for name, door in table().items():
        require(door["about"] and len(door["ops"]) >= 3, f"{name} has no jobs or no line on what it is")
        for op in door["ops"]:
            tool = next((tool for tool in op["tool"] if tool in specs), "")
            if not tool and (op.get("elsewhere") or SEARCH in op["tool"]):  # search is every route's own answer, not a registry tool
                continue
            require(tool, f"{name} {op['do']}: there is no such tool")
            given = fit(specs[tool], op["ex"], op=op, door=True)[0]
            require(problem(specs[tool], given) == ([], ""), f"{name} {op['do']}: its example is refused by {tool}")
            require(name not in READ_DOORS or may_look(name, tool, specs[tool]), f"{name} only reads, but {op['do']} runs {tool}")
            jobs += 1
    listing = sum(len(described(name)[0]) + len(json.dumps(described(name)[1])) for name in table())
    require(8 <= len(tool_names()) <= 14 and listing < 12_000, f"{len(tool_names())} doors, {listing} characters: too much for every session")
    require(all(spec.mutability_class == ("read" if name.removeprefix("neyvia.") in READ_DOORS else spec.mutability_class)
                for name, spec in specs.items() if name in tool_names()) and set(OBSERVES) <= set(specs), "a reading door is not marked as reading")
    return {"doors": len(tool_names()), "jobs": jobs, "characters": listing}


def first_call(root):
    """doors.first-call: the right idea with imperfect inputs works or comes back ready to send. The answer names the
    exact tool and what was read as what; a missing input names its type and the same call filled in; a target read from
    the words of a change is never used without the caller sending it, and words that name a change without ordering it start nothing."""
    from .tool_doors import through
    registry, _, caller = _workspace(root)
    ran = []

    def call(tool, given):
        registry.prepare_arguments(tool, given)
        ran.append((tool, given))
        return {"ok": True, "result": {}}
    ask = lambda door, given: through("neyvia." + door, given, call, registry._specs, folder=str(caller))  # noqa: E731
    reads = [
        ("look", {"file": "README.md"}, "workspace.read", "path"), ("look", {"do": "list files", "path": "src"}, "neyvia.files.list", "path"),
        ("find", {"do": "grep def total_price"}, "workspace.search", "query"), ("agents", {"do": "wait", "helper_id": "hlp-448a65b06304", "timeout": "5"}, "neyvia.helper.wait", "id"),
        ("run", {"script": "print(1)", "timeout": "30s"}, "neyvia.program.run", "code"), ("plan", {"steps": ["Read it", "[x] Fix it"]}, "neyvia.plan.update", "plan"),
        ("check", {"do": "waiting", "question": "Blue or green?", "options": "blue, green", "choice": "green"}, "neyvia.waiting.check", "proposal"),
        ("look", {"do": "neyvia.files.stat", "path": "README.md"}, "neyvia.files.stat", "path")]
    for door, given, tool, field in reads:
        answer = ask(door, given)
        require(ran and ran[-1][0] == tool and ran[-1][1].get(field) not in (None, ""), f"{door} {given}: ran {ran[-1:] or answer}")
        require(answer.get("used") == tool or (answer.get("result") or {}).get("used") == tool, f"{door} does not say it used {tool}")
    count = len(ran)
    missing = ask("change", {"do": "move", "path": "README.md"})
    require(missing["status"] == "inputs_needed" and [row["field"] for row in missing["missing"]] == ["to"] and missing["missing"][0]["type"]
            and missing["example"]["arguments"]["from"] == "README.md", f"a missing input is not asked for with a filled-in call: {missing}")
    aimed = ask("change", {"do": "delete README.md"})
    require(aimed["status"] == "confirm_target" and "README.md" in json.dumps(aimed["example"]), f"a delete took its target from words: {aimed}")
    strange = ask("change", {"do": "trash", "path": "README.md", "force": True})
    require(strange["status"] == "inputs_needed" and "force" in strange["error"], f"a change ran with an input nobody knows: {strange}")
    vague = ask("make", {"prompt": "a brass lantern"})  # the closest jobs, or every job when no word of it is in one
    jobs = vague.get("choices") or vague.get("can")
    require(vague["ok"] is False and vague["error"] and len(jobs) >= 2 and all(one["example"] for one in jobs), f"a vague ask did not list jobs: {vague}")
    # The first is a real search that once opened a new chat: its words name a change without ordering it.
    named = [("agents", "chats that use the model opus"), ("plan", "the timer I started"), ("make", "coin sound for pickups"), ("run", "meditation rooms on naming")]
    for door, words in named:
        answer = ask(door, {"do": words})
        require(len(ran) == count and answer["status"] == "confirm_target" and answer["example"]["arguments"],
                f"{door} {words!r} only names a change, yet: {ran[count:] or answer}")
    require(ask("look", {})["status"] == "menu" and len(ran) == count, "a call that could not run still ran something")
    ask("make", {"do": "make a 3d model of a low poly lamp"})
    require([tool for tool, _ in ran[count:]] == ["neyvia.forge.model3d"],
            f"words that order a change did not start it: {ran[count:]}")
    return {"ranAtOnce": len(reads), "cameBackReady": 4, "namedNotOrdered": len(named)}


def never_wider(root):
    """doors.never-wider: a door call meets the same gate as the exact call. look and find never change anything, a
    refusal is the exact tool's own, and the chat's card, recap and approval name the exact tool."""
    from .neyvia_gateway import NeyviaToolGateway
    from .tool_doors import seen, tool_names
    root = Path(root)
    (root / "README.md").parent.mkdir(parents=True, exist_ok=True)
    (root / "README.md").write_text("hello\n", encoding="utf-8")
    (root / ".git").mkdir(exist_ok=True)
    gateway = NeyviaToolGateway(root, managed_capabilities=False)
    turned = gateway.call_native("neyvia.look", {"do": "neyvia.files.trash", "path": "README.md"})
    require("changes_something" in json.dumps(turned) and (root / "README.md").exists(), f"look ran a change: {turned}")
    # A read-only chat: each change is refused the same way by its exact name and through its door, and nothing is written.
    pairs = [("neyvia.change", "write", "workspace.write", {"path": "new.txt", "content": "x"}),
             ("neyvia.remember", "save", "neyvia.memory.remember", {"key": "port", "content": "5173", "requestId": "port-1"}),
             ("neyvia.agents", "start", "neyvia.helper.start", {"brief": "Count the files. Change nothing."}),
             ("neyvia.make", "app", "neyvia.app_sdk.new", {"path": str(root / "app"), "name": "Shop", "kind": "web"})]

    def outcome(tool, given):
        try:
            answer = gateway.call_native(tool, given)
        except Exception as error:  # noqa: BLE001 - a refusal is the answer here
            return type(error).__name__
        return str(answer.get("status")), str(answer.get("error"))[:120]
    for door, do, tool, given in pairs:
        exact, through_door = outcome(tool, given), outcome(door, {"do": do, **given})
        require(exact == through_door and "completed" not in exact, f"{door} answered {through_door} where {tool} answers {exact}")
    require(not (root / "new.txt").exists() and not (root / "app").exists(), "a refused change was written")
    for door, given, tool in (("look", {"path": "README.md"}, "workspace.read"), ("change", {"do": "move", "from": "a", "to": "b"}, "neyvia.files.move")):
        name, shown = seen("mcp__neyvia__" + door, given)
        require(name == "mcp__neyvia__tools_call" and shown["tool"] == tool, f"the chat shows {door} as {shown}")
    require(all(gateway.native._specs[name].mutability_class != "none" or name not in {"neyvia.look", "neyvia.find"} for name in tool_names()), "a reading door is marked as changing")
    return {"sameGate": len(pairs), "lookNeverChanges": True, "cardsNameTheTool": True}


def caller_folder(root):
    """paths.caller-folder: a relative path is the caller's folder; a file that is only in Neyvia's own folder is still
    found there; a new output goes to the caller's folder; the answer says the full path; the scope checks judge it, so
    `..` opens nothing; a path inside another PC or a workspace tool's own relative path is left alone."""
    from .caller_paths import calling_from, full_paths
    from .tool_doors import entering
    registry, home, caller = _workspace(root)
    specs = registry._specs
    spell = lambda path: str(path).replace("\\", "/")  # noqa: E731
    read = lambda tool, given, folder=caller: full_paths(tool, specs[tool].input_schema, given, folder, home)  # noqa: E731
    given, notes = read("neyvia.image.check", {"path": "shots/menu.png"})
    require(given["path"] == spell(caller / "shots/menu.png") and given["path"] in notes[0], f"a relative input was not read from the caller's folder: {given} {notes}")
    require(read("neyvia.files.stat", {"path": "src/only-here.txt"})[0]["path"] == spell(home / "src/only-here.txt"), "a file only in Neyvia's folder is no longer found")
    require(read("neyvia.files.stat", {"path": "shots/none.png"})[0]["path"] == spell(caller / "shots/none.png"), "a missing file is not named in the caller's folder")
    require(read("neyvia.ears.make", {"want": "a coin", "out": "src/only-here.txt"})[0]["out"] == spell(caller / "src/only-here.txt"), "a new output did not go to the caller's folder")
    moved = read("neyvia.files.move", {"from": "README.md", "to": "src/README.md"})[0]
    require(moved == {"from": spell(caller / "README.md"), "to": spell(caller / "src/README.md")}, f"a move kept a relative end: {moved}")
    require(read("neyvia.devices.files.fetch", {"device": "office", "from": "C:/a.md", "to": "a.md"})[0]["from"] == "C:/a.md", "a path on another PC was rewritten")
    for tool, args in (("neyvia.image.check", {"path": "C:/full/menu.png"}), ("neyvia.image.check", {"path": "https://example.com/a.png"}), ("neyvia.image.check", {"path": "~/a.png"})):
        require(read(tool, args) == (args, []), f"a full path was touched: {args}")
    require(read("workspace.read", {"path": "README.md"}) == ({"path": "README.md"}, []), "a workspace path was rewritten")
    require(read("neyvia.image.check", {"path": "shots/menu.png"}, None) == ({"path": "shots/menu.png"}, []), "a call from nowhere was given a folder")
    climbed = read("neyvia.files.stat", {"path": "../../outside.txt"})[0]["path"]
    require(".." not in climbed and climbed == spell(os.path.normpath(caller / "../../outside.txt")), "`..` reaches the scope checks unresolved")
    with calling_from(caller):  # inside a program or a CL line the folder is carried
        carried, said = entering(specs["neyvia.files.stat"], {"file": "src/app.py"}, None, home)
    require(carried == {"path": spell(caller / "src/app.py")} and len(said) == 2, f"a call inside a program lost the caller's folder or a repair: {carried} {said}")
    from .neyvia_gateway import NeyviaToolGateway
    gateway = NeyviaToolGateway(home, managed_capabilities=False)
    with calling_from(caller):
        line = gateway.call_native("neyvia.cl", {"lines": 'files.stat(path="src/app.py")'})
    require(spell(caller / "src/app.py") in json.dumps(line).replace("\\\\", "/"), f"a CL line reads a relative path elsewhere: {json.dumps(line)[:400]}")
    return {"callerFirst": True, "neyviaFallback": True, "outputsToCaller": True, "dotsResolvedBeforeScope": True, "clLines": True}


def tool_map(root):
    """tools.map: every tool is in one named category; what search leaves out is still callable and has its reason;
    discovery answers the door call first, then exact tools with which of two to prefer."""
    from . import tool_map as tools
    from .tool_doors import door_of
    registry, _, _ = _workspace(root)
    names = [name for name in registry._specs if not door_of(name)]
    lost = [name for name in names if tools.category_name(name) == "Other"]
    require(not lost, f"tools without a category: {lost[:8]}")
    hidden = {name: tools.left_out(name) for name in names if not tools.listed(name)}
    require(hidden and all(len(why) > 10 for why in hidden.values()), "a tool is left out of search without a reason")
    for tool in tools._map()["prefer"]:
        require(tool in registry._specs, f"a line says when to prefer {tool}, which does not exist")
    found = [row["name"] for row in registry.search("show me the tools", limit=20)]
    require(not set(found) & set(hidden), "search lists a tool it says it leaves out")
    registry.prepare_arguments(next(name for name in hidden if not registry._specs[name].input_schema.get("required")), {})
    answer = tools.search(registry.list_tools(include_unavailable=True), "move a file to another folder", 5, registry.root)
    require(answer["doors"][0]["tool"] == "neyvia.change" and answer["doors"][0]["arguments"]["do"] == "move"
            and answer["tools"][0]["name"] == "neyvia.files.move", f"search does not start with the door: {answer}")
    groups = tools.search(registry.list_tools(include_unavailable=True), "", 5)["categories"]
    require(10 <= len(groups) <= 20 and all(row["tools"] for row in groups), f"{len(groups)} categories")
    return {"tools": len(names), "categories": len(groups), "leftOut": len(hidden)}


def examples(root):
    """tools.examples: every tool has one short example call, and the tool's own schema accepts it."""
    from .tool_doors import door_of, problem
    from .tool_map import describe, example
    registry, _, _ = _workspace(root)
    none, refused = [], []
    for name, spec in registry._specs.items():
        if door_of(name):
            continue
        shown = example(name, spec.input_schema)
        if shown is None:
            none.append(name)
        elif problem(spec, shown) != ([], ""):
            refused.append(name)
    require(not none and not refused, f"no example: {none[:8]}; refused by their own schema: {refused[:8]}")
    require(describe("neyvia.files.move", "", registry._specs["neyvia.files.move"].input_schema)["example"].keys() == {"from", "to"}, "tools_describe shows no example")
    return {"tools": len(registry._specs), "withExample": len(registry._specs)}


CASES = (doors_table, first_call, never_wider, caller_folder, tool_map, examples)


def self_check(root=None):
    import tempfile
    with tempfile.TemporaryDirectory(prefix="neyvia-doors-", ignore_cleanup_errors=True) as scratch:
        base = Path(root) if root else Path(scratch)
        observed = {identity: case(base / case.__name__) for identity, case in zip(CONTRACTS, CASES)}
    return {"ok": True, "contracts": CONTRACTS, "checks": [{"contract": identity, "ok": True} for identity in CONTRACTS],
            "cases": [{"id": identity, "contracts": [identity], "ok": True, "observed": row} for identity, row in observed.items()]}
