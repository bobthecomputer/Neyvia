"""Generate the agent skills: one page for Neyvia and one for each door an agent meets first.

Until 15 Dec every manual family was a skill of its own: 153 names and descriptions in every session's context, most of
them a file name. Now the eleven doors (config/neyvia_tool_doors.json) each have one page that holds their jobs with a
call ready to send and names the manuals behind them; a manual's text loads when it is asked for, through
find(do="manual", id=...). Run with --check to fail on missing or stale pages. No network or service GETs.
"""
from __future__ import annotations
import json
import hashlib
import re
import runpy
import sys
from collections import Counter
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
SKILLS = REPO / "plugins/neyvia/skills"
# This layer is a native Neyvia tool surface, not a Claude plugin skill.
NATIVE_ONLY_MANUALS = {"redteam"}
DESCRIPTIONS = {
    "image-studio": "Generate and edit images, inpaint, make variations, upscale, build asset packs and 3D models in Neyvia Image Studio; inspect jobs and library. Provider use requires the existing approval.",
    "hill-climb": "Use Neyvia Improvement Lab, measured experiments, evolution and the RSI self-improvement loop; inspect proposals, builds, receipts and owner policy.",
    "workflows": "Create, save, run, stop, resume, schedule and improve Neyvia Routines, with daytime autonomous or overnight Night Shift handoff and receipts.",
    "nightshift": "Work on its own: hand off tasks with budgets and evidence; start, stop, inspect and read the recap. Night Shift is no longer a separate mode: a chat waiting on the person decides the safe part itself while they are away (neyvia.waiting.check).",
    "media-review": "Review a render, cut or score (black, frozen or repeated frames, edge-cut or tiny text via LAYA; silence, clipping, loudness; spec), watch a folder of renders, and raise a Neyvia alert when one has a problem.",
    "forge": "Make a 3D model from words or a picture (neyvia.forge.model3d), check and refine it. The kit that builds and tests whole games and mods does not come with Neyvia; its tools say so.",
    "prove": "After you change code: see which changed lines the check would pass without, find which edit broke it, try several fixes at once, say what the code does differently now, and keep a proven claim true for the next agent.",
    "agents": "Start and follow Neyvia chats: owner chats take priority, helpers yield, failures keep their reason and Try again. Inspect, stop or restore running work through its owner.",
    "main-chat-work": "Use orchestration when the owner asks for a plan. For script or hand-off work, or when told to proceed, do the work yourself if helpers are unavailable; never wait for an approval click.",
    # Families whose catalog row is only their file name get one plain sentence: what it does and when to use it.
    "assigned-ports": "Give a test or proof run its own block of ports and a scratch output folder so it never collides with the live app; use when starting a server beside live Neyvia.",
    "browser-side-pane": "Read and drive the browser pane beside the chat (its tabs, the page it shows, what changed); use when you need the page the person sees next to the conversation.",
    "browser-ui": "How Neyvia's built-in browser looks and behaves for the person (tabs, address bar, search, agent tabs); use when changing or checking the browser's screens.",
    "claude-mod-awareness": "Checks that a fresh Claude Code chat sees Neyvia's workspace through the mod (snapshots, runs, comments); use when testing the Claude Code mod end to end.",
    "efficiency-research": "The efficiency research log: record a measured speed or cost result with its source and check the log stays consistent; use whenever you report an efficiency number.",
    "efficient-context": "Read big files and records page by page instead of whole, so long work fits in context; use when a file or result is too large to read at once.",
    "evolve": "Improve a piece of code by trying many variants, judging each for real and keeping the winner; use when a function must get faster or better and a measurable check exists.",
    "evolve-moves": "The library of code improvement moves the evolve engine tries, learns from winners and retires; use when adding or inspecting those moves.",
    "laya-2d": "Clean up and improve 2D game art (pixel art, sprite sheets, animation, cut-outs, scans) with LAYA judging each edit; use for any sprite or 2D asset fix.",
    "laya-3d": "Build, check and improve 3D models in Blender or a game editor with LAYA judging every change; use for any 3D asset work.",
    "laya-3d-image": "Turn a picture or drawing sheet into a 3D model: LAYA reads it, writes a shape program and compares renders; use when you have an image and need a model.",
    "laya-craft": "LAYA judges files the Craft apps make (documents, slides, images, audio, sheets, drawings, designs, films) against a brief; use after making a file to check it.",
    "laya-ui-fix": "Fix a web screen's layout or style problem with small patches, each checked by a fresh render; use when a screen has a visible defect to repair.",
    "ears": "Listen to any sound file or video track through CL: words with timings, silences, clipping, loudness and a spectrogram, each edit reread; use whenever a task needs to hear audio.",
    "laya-video-ears": "Check the sound of a video: picture and sound in sync, silence, clipping and loudness; use after rendering a film with audio.",
    "laya-vision": "How LAYA looks at screenshots: lenses that find defects, with new lenses kept only when they prove right; use when a screen check needs a new kind of look.",
    "manual-depth-report": "Report on which manuals carry real guards, goals and recovery, with a small comparison; read when judging manual quality.",
    "manual-recovery-report": "Benchmark of how well agents recover on Notes and Files tasks with and without manuals; read when judging whether manuals help.",
    "mcp": "Connect Neyvia to outside MCP servers, then find and call their tools; use when a task needs a tool another MCP server offers.",
    "published-addons": "Acceptance list for downloadable add-ons (LAYA, offline dictation, packs): pinned checksums and install checks; read when changing add-on downloads.",
    "rel-release-harness": "Release storage checks run in a throwaway browser store; use when changing how a release keeps data in the browser.",
    "remote-ui": "Pointer to the remote control manual, how the person drives Neyvia from another device; load the remote manual instead of this one.",
    "sidebar-cleanup": "Tidy the chat sidebar: see which chats can be archived, archive them and keep protected ones; use when the sidebar is cluttered.",
    "taste-efficiency": "Evidence from the design taste and cost benchmark (task runs, usage, renders); read when comparing design quality per cost.",
}
# Generated test-case families are not tools an agent picks: they stay as files (case-skills/, next to skills/) and in
# the manuals, so their contracts and manual_load keep working, but no agent skill list or pack carries them.
CASE_FAMILY = re.compile(r"(?i)^(?:c7e-|proofs(?:$|-))")
CASE_ONLY_TOOLS = {"terminal.exec", "workspace.read", "neyvia.verify", "neyvia.verify.status", "neyvia.verify.edges",
                   "neyvia.verify.edges.status"}
CASE_SOURCES = {"assigned-ports", "claude-mod-awareness", "manual-depth-report", "manual-recovery-report", "published-addons",
                "rel-release-harness", "taste-efficiency", "remote-ui"}


def inventory():
    rows = {row["id"]: row for row in json.loads((REPO / "config/neyvia_manuals.json").read_text(encoding="utf-8"))["manuals"]
            if row["id"] not in NATIVE_ONLY_MANUALS}
    for directory, suffix in (("manuals/cl", ".cl"), ("docs/manuals", ".md")):
        if not (REPO / directory).is_dir():  # a worktree that leaves it out made pages without six manuals, silently
            raise SystemExit(f"{directory} is missing in this checkout, and the pages would lose the manuals in it. Add that folder, then run this again.")
        for path in sorted((REPO / directory).glob("*" + suffix)):
            identity = path.stem
            if identity in NATIVE_ONLY_MANUALS:
                continue
            if identity not in rows:
                rows[identity] = {"id": identity, "description": identity.replace("-", " "), "sourceOnly": path.relative_to(REPO).as_posix()}
    return rows


def is_case_family(identity, row=None):
    """True for generated case families: c7e-*, proofs*, report/proof-harness sources, and families whose only
    tools are the shell, file reads and the verify runner (their contracts run; an agent never picks them)."""
    row = row or inventory()[identity]
    if CASE_FAMILY.match(identity) or identity in CASE_SOURCES:
        return True
    if row.get("sourceOnly"):
        return False
    tools = manual_details(row)[1]
    return bool(tools) and set(tools) <= CASE_ONLY_TOOLS


def unopenable():
    """Named manuals that find(do="manual") cannot open under that very name (there must be none)."""
    sys.path.insert(0, str(REPO / "src"))
    from grant_agent.neyvia_manuals import records
    known = {row["id"] for row in records()}
    return sorted(identity for door in families().values() for identity, _ in door if identity not in known)


def empty_descriptions():
    """Listed families whose description is only their file name (a contract: there must be none)."""
    return sorted(identity for door in families().values() for identity, about in door
                  if about.strip().lower() == identity.lower().replace("-", " "))


def manual_details(row):
    data = json.loads((REPO / row["path"]).read_text(encoding="utf-8"))
    chapters = list(data.get("chapters", {}))
    tools = {a["tool"] for c in data.get("chapters", {}).values() for a in c.get("actions", {}).values()}
    digest = ""
    if row.get("clSource"):
        source = (REPO / row["clSource"]).read_text(encoding="utf-8")
        digest = hashlib.sha256(source.encode()).hexdigest()
        authored = set()
        for line in source.splitlines():
            if line.startswith("-- @record "):
                record = json.loads(line[len("-- @record "):])
                if record.get("section") == "actions" and record.get("data", {}).get("tool"):
                    authored.add(record["data"]["tool"])
            elif line.startswith("-- @manual "):
                chapters = list(json.loads(line[len("-- @manual "):]).get("chapters", {})) or chapters
        if authored:
            tools = authored
    return chapters, sorted(tools), digest


# Families whose tools do not say which door they belong to, and the few their tools would put in the wrong place.
FAMILY_DOOR = {
    "browser": "apps", "browser-side-pane": "apps", "browser-ui": "apps", "dictation": "apps", "voice": "apps", "mcp": "apps",
    "gemini": "agents", "antigravity": "agents", "model-routing": "agents", "orchestration-plans": "agents", "sidebar-cleanup": "agents",
    "handoff-recovery": "agents", "adaptive-work": "plan", "creativity": "plan", "options-architecture": "plan", "ears": "check",
    "laya-craft": "check", "laya-vision": "check", "laya-video-ears": "check", "laya-ui-fix": "check", "design": "check",
    "efficiency-research": "check", "taste": "check", "laya-2d": "make", "laya-3d": "make", "laya-3d-image": "make", "evolve": "run",
    "evolve-moves": "run", "efficient-context": "look", "notes": "remember", "views-and-scenes": "show", "settings": "show",
    "working-with-paul": "neyvia", "neyvia": "neyvia", "neyvia-core": "neyvia", "neyvia-reference": "neyvia", "onboarding": "neyvia",
    "harness-mods": "neyvia", "modules": "neyvia", "updates": "neyvia", "manage": "neyvia", "hello-module": "", "second-look": "",
    "taste-harness": "", "creative-records": ""}
# What a door's page adds to its jobs: the things an agent got wrong when only the manual said them.
NOTES = {
    "run": "Hand off a workflow or a task: mode=\"autonomous\" starts now within its budget and may ask the person; mode=\"night\" waits for "
           "23:00 (or starts now at night) and keeps questions for the morning.",
    "agents": "A helper is a chat linked under yours and works at this chat's own permission level; an outside chat's helpers read only "
              "unless you send permissionMode=\"workspace\". The same start sent again within ten minutes returns the first helper.",
    "check": "A check that looked at nothing says so; that is not a pass. Name the file, the page or the claim you want checked.\n\n"
             "You changed code and the check is green: that says the check passes, not that it saw your change. Send `prove` with the check's "
             "command before you say done. It takes pieces of your change out in a copy and names the lines the check passes without: nothing "
             "proves those yet, or they are not needed. Read them, then write the case that fails without them, or take them out on purpose. "
             "Name the test file that covers the change, not the whole suite. Broke something after several edits: `what broke it`. Two or "
             "more fixes in mind: `race`. After a refactor: `before and after`, whose answer you can quote. `still holds` lists what "
             "earlier work proved here; an edit of such a line brings one note, so keep it true or say what is true now. A check that talks "
             "to another computer or writes elsewhere is repeated only when you ask.",
    "change": "A change never takes its target from the words of `do`: the path, the page or the person goes in its own input.",
    "neyvia": "Starting without a project is normal: a new chat then gets a private folder of its own. When the person asks to make it a "
              "project, tools_call the tool neyvia.chat.make_project from this chat: it copies the files into a new project and keeps the "
              "conversation. Never overwrite an existing folder or choose another project without saying so.",
}


def _door_modules():
    sys.path.insert(0, str(REPO / "src"))
    from grant_agent import tool_doors, tool_map
    return tool_doors, tool_map


_families = {}


def families():
    """{door or "neyvia": [(manual id, one plain line)]}: where each manual an agent may need is named. Generated test-case
    families and those whose tools search never offers are left out; find(do="manual") still loads them by id. A page in
    docs/manuals that is no registered manual is left out too: nothing can open it."""
    if _families:
        return _families
    doors, tool_map = _door_modules()
    found = {name: [] for name in ("neyvia", *doors.table())}
    for identity, row in sorted(inventory().items()):
        if row.get("sourceOnly"):
            continue
        tools = manual_details(row)[1]
        door = FAMILY_DOOR.get(identity)
        if door is None:
            near = Counter(tool_map.door_for(tool) for tool in tools if tool_map.door_for(tool))
            door = near.most_common(1)[0][0] if near else ""
        if not door or is_case_family(identity, row) or tools and not any(tool_map.listed(tool) for tool in tools):
            continue
        about = DESCRIPTIONS.get(identity, row["description"]).rstrip(".") + "."
        found[door].append((identity, about.replace("Paul's", "the person's").replace("Paul", "the person")))  # shipped to everyone
    _families.update(found)
    return _families


def skill_names():
    return ["neyvia", *("neyvia-" + name for name in _door_modules()[0].table())]


def render(name, *, harness="claude-code"):
    doors, _ = _door_modules()
    page = runpy.run_path(str(REPO / "plugins/neyvia-core/mcp/parity.py"))
    door = name.removeprefix("neyvia-") if name != "neyvia" else ""
    lines = []
    if door:
        row = doors.table()[door]
        description = row["about"] + " Every job with a call ready to send, and the manuals behind it."
        lines += [f"Call Neyvia's `{door}` tool with the job in `do` and its inputs beside it. Each line is a call ready to send:", ""]
        lines += [f"- {json.dumps({'do': op['do'], **op.get('ex', {})}, ensure_ascii=False)}" + (" also: " + ", ".join(op["say"][:4]) if op.get("say") else "")
                  for op in row["ops"]]
        lines += ["", "A call that misses something comes back filled in, ready to send. `used` names the exact tool that ran; "
                  "tools_describe gives its full inputs."]
    else:
        description = ("Start here for Neyvia, the tools this PC adds to yours: files, web, memory, other agents, images, 3D, video, "
                       "documents, games, apps and checks. Use it when your own tools do not reach something, or when a Neyvia call fails.")
        lines += [page["INTRO"].strip(), "", page["HABITS"].strip(), "", "Pages with every job of a door: " + ", ".join(skill_names()[1:]) + "."]
    if NOTES.get(door or "neyvia"):
        lines += ["", NOTES[door or "neyvia"]]
    if harness != "claude-code":
        lines += ["", "Without MCP, send the same call through the command bridge at the end of the installed pack instructions: "
                  f"`<bridge> call --tool {door or 'look'} --arguments '{{...}}'`."]
    lines += ["", "## Manuals", "", "Load one only when the task needs more than the lines above: "
              "`find` with {\"do\": \"manual\", \"id\": \"<id>\"}, or `cl` with lines `help(\"<id>\")`.", ""]
    lines += [f"- {identity}: {about}" for identity, about in families()[door or "neyvia"]]
    # In Neyvia's own chats one page is advertised; the others open by name, so a turn starts with one line of skills.
    quiet = "disable-model-invocation: true\n" if harness == "claude-code" and door else ""
    return (f"---\nname: {name}\ndescription: {json.dumps(description, ensure_ascii=False)}\n{quiet}---\n\n" + "\n".join(lines)
            + "\n\n<!-- Generated by scripts/build_claude_plugin_skills.py from config/neyvia_tool_doors.json and the manuals. -->\n")


def route_view(check, staged):
    """Keep the public literal PORTED view for existing AST-only consumers."""
    path = REPO / "plugins/neyvia/mcp/neyvia_mcp.py"
    policy = json.loads((REPO / "plugins/neyvia/parity.json").read_text(encoding="utf-8"))
    names = sorted(name.removeprefix("neyvia.") for name in policy["tools"])
    expected = "# BEGIN GENERATED PORTED\nPORTED = frozenset({\n" + "".join("    " + json.dumps(name) + ",\n" for name in names) + "})\n# END GENERATED PORTED"
    source = path.read_text(encoding="utf-8")
    start = source.index("# BEGIN GENERATED PORTED")
    end = source.index("# END GENERATED PORTED", start) + len("# END GENERATED PORTED")
    if source[start:end] == expected:
        return True
    if check or staged:
        print("Out of date: generated MCP PORTED view; run the skill builder in source first")
        return False
    path.write_text(source[:start] + expected + source[end:], encoding="utf-8", newline="\n")
    return True


def sync_core(check):
    stale = []
    source = REPO / "plugins/neyvia-core"
    for path in [source / "parity.json", *sorted((source / "mcp").glob("*.py"))]:
        target = REPO / "plugins/neyvia/core" / path.relative_to(source)
        if not target.exists() or target.read_bytes() != path.read_bytes():
            stale.append(str(target.relative_to(REPO)))
            if not check:
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_bytes(path.read_bytes())
    if check and stale:
        print("Out of date shared Claude core: " + ", ".join(stale))
        return False
    return True


def write_pages(folder, pages, check):
    """Write the pages into a skills folder and remove the pages this script made before. Returns what was out of date."""
    stale = []
    for name, expected in pages.items():
        path = folder / name / "SKILL.md"
        if path.is_file() and path.read_text(encoding="utf-8") == expected:
            continue
        stale.append(name)
        if not check:
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(expected, encoding="utf-8", newline="\n")
    for path in sorted(folder.glob("*/SKILL.md")):
        if path.parent.name in pages or "scripts/build_claude_plugin_skills.py" not in path.read_text(encoding="utf-8"):
            continue  # a page someone wrote by hand stays
        stale.append(path.parent.name)
        if not check:
            path.unlink()
            try:
                path.parent.rmdir()
            except OSError:
                pass
    return stale


def main(argv):
    check = "--check" in argv
    sys.path.insert(0, str(REPO / "src"))
    from grant_agent.harness_mods import sync_routes
    route_stale = sync_routes(check or "--out" in argv)
    if route_stale and (check or "--out" in argv):
        print("Out of date registered tool routes: " + ", ".join(route_stale) + "; run scripts/build_harness_mods.py")
        return 1
    if not sync_core(check):
        return 1
    if not route_view(check, "--out" in argv):
        return 1
    target = Path(argv[argv.index("--out") + 1]) if "--out" in argv else SKILLS
    empty = empty_descriptions()
    if empty:
        print("Manuals with an empty description (write one plain sentence in DESCRIPTIONS): " + ", ".join(empty))
        return 1
    closed = unopenable()
    if closed:
        print("The pages name manuals nobody can open: " + ", ".join(closed))
        return 1
    stale = write_pages(target, {name: render(name) for name in skill_names()}, check)
    if check and stale:
        print("Out of date: " + ", ".join(stale))
        return 1
    if check:
        sys.path.insert(0, str(REPO / "src"))
        from grant_agent.proofs_mod_parity import route_failures
        failures = route_failures()
        if failures:
            print(json.dumps({"ok": False, "contract": "mod.parity.complete", "failures": failures}))
            return 1
    print(json.dumps({"ok": True, "skills": len(skill_names()), "manualsNamed": sum(map(len, families().values())),
                      "changed": len(stale), "check": check}))
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
