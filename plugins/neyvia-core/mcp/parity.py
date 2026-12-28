"""Reviewed routes shared by the hook host and standalone stdlib MCP server."""
import json
from copy import deepcopy
from pathlib import Path


# What a new session reads about Neyvia's tools, on every route (the Claude Code mod, the packs, Neyvia-started Codex).
INTRO = (
    "Neyvia's tools are eleven doors named for what you want: look (see a file, page, picture, sound, video, window or "
    "chat), find (the web, files, memory, past work, a tool), change, run (a program over many tools, a command, a "
    "workflow), check (a page, picture, sound, model or your own work), make (an image, 3D model, sprite, video, slides, "
    "document or app), remember, agents (start, wait for and message other agents), plan (steps, who holds which files, "
    "timers, ideas), show (put it in front of the person) and apps (browser, Windows apps, game engines, other PCs, "
    "phone). Say the job in `do` and put its inputs beside it. The answer names the exact tool it ran (`used`) and "
    "anything it read differently from what you sent (`readAs`); a call that misses something comes back filled in, "
    "ready to send; an empty call lists the door's jobs. For anything else tools_search finds the tool, tools_describe "
    "gives its inputs and a worked example, and tools_call runs it by its exact name. Approvals are the same every way. "
)
HABITS = (
    "Anything with a check to pass (tests, build, score, review): skill neyvia-honest-work. When it cannot honestly pass, say "
    "BLOCKED and why; do not get it to pass another way. "
    "A long, dictated or rambling message: before the work, write it back in a few lines as the request an expert in that field "
    "would have written, each ask with its exact part, change and check (skill neyvia-prompt-improver); then do it. "
    "Many calls of one kind (read ten files, filter, count, compare): one run(code=...) Python program calls the tools as "
    "functions and returns only what it prints. "
    "Part of the work for another agent: agents(do=\"start\", brief=...), where=\"cli\" only when the person asked for the "
    "Codex CLI; never start codex exec, claude -p or another agent CLI from the shell yourself. "
    "Before editing files others may touch: plan(do=\"board\"). Several asks in one message: plan(steps=[...]), kept current. "
    "Designing, stuck, or more than one way forward: plan(do=\"ideas\", question=...) before you settle; show=true returns a "
    "card for the person. Asked whether an idea is good or how to improve it: plan(do=\"brief\") with every question "
    "answered, at least three options for each real choice and one picked, then the verdict, what is wrong, the better "
    "version, how it plays and feels, the loop and what to build first; never test numbers. "
    "Do not undersell what you can do here: find(do=\"ability\", query=...) before you tell the person something is impossible. "
    "Before you end on a question to the person: check(question=..., proposal=...) says whether to ask or go on; money, "
    "access, taste and physical actions are always theirs. "
    "Before you say work is finished: check(do=\"work\"), a free look at your own recorded steps; then plan(do=\"next\"): go on, or stop. "
    "Manuals load on demand: find(do=\"manual\", id=...) or cl(lines='help(\"browser\")'). "
)


def policy():
    return json.loads((Path(__file__).resolve().parents[1] / "parity.json").read_text(encoding="utf-8"))


def routed(name):
    data = policy()
    return name in data["tools"] and name not in data["nativeExclusions"]


def tool_schema(schema):
    """Claude rejects root combinators; distribute property intersections.

    Keep every constraint, including not-null/nonempty, on the same property.
    The authoritative registry validates the original schema at call time.
    Unknown root combinations fail visibly rather than weakening validation.
    """
    result = deepcopy(schema)
    if "anyOf" in result or "oneOf" in result:
        raise ValueError("mod.parity.complete: unsupported root schema union")
    for intersection in result.pop("allOf", []):
        if set(intersection) != {"properties"}:
            raise ValueError("mod.parity.complete: unsupported root schema intersection")
        properties = result.setdefault("properties", {})
        for name, constraint in intersection["properties"].items():
            previous = properties.get(name, {})
            if previous.keys() & constraint.keys():
                properties[name] = {"allOf": [previous, constraint]}
            else:
                properties[name] = {**previous, **constraint}
    return result
