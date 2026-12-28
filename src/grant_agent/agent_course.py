"""The short course for agents: the calls they most often get wrong, each with the call that works.

config/agent_course.json is the only list. Its chapter in the manuals is written from it, and every call in it is put
through the same argument check as a live call, so a renamed tool or field shows up here first.

    python -m grant_agent.agent_course           # check every call and the chapter
    python -m grant_agent.agent_course --write   # after editing the list: write the chapter again
"""
from __future__ import annotations

import json
import re
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
COURSE = REPO / "config" / "agent_course.json"


def load(path=COURSE) -> dict:
    return json.loads(Path(path).read_text(encoding="utf-8"))


def lines(course: dict) -> list[str]:
    """The chapter's text, one line per mistake: what goes wrong, the real call, what to read in the answer."""
    call = lambda row: row["tool"] + " " + json.dumps(row["arguments"], ensure_ascii=False)
    return [course["intro"], *(f"{row['wrong']} Do this: {' then '.join(call(one) for one in row['calls'])}. {row['look']}" for row in course["lessons"])]


def chapter(course: dict) -> dict:
    return {"title": course["chapter"]["title"], "state": {}, "actions": {}, "checks": {}, "procedures": {}, "judge": {},
            "pitfalls": [], "frontier": [], "guidance": lines(course)}


def _cl_problems(text: str, registry) -> list[str]:
    """A CL call is only as right as the calls inside it: a procedure has to exist, a plain call has to fit its tool."""
    from .cl.parser import parse_action
    problems = []
    for line in text.split("\n"):
        if line.startswith(("G:", "G-", "done(", "plan(")):
            continue
        run = re.match(r"run ([\w-]+)\.([\w.-]+)\(", line)
        if run:
            source = REPO / "manuals" / "cl" / f"{run.group(1)}.cl"
            if not source.is_file() or f"\nP {run.group(2)}(" not in source.read_text(encoding="utf-8"):
                problems.append(f"no procedure {run.group(1)}.{run.group(2)}")
            continue
        action = parse_action(line)
        name = action.name if action.name in registry._specs else "neyvia." + action.name
        if name not in registry._specs:
            problems.append(f"no tool {action.name}")
            continue
        registry.prepare_arguments(name, action.arguments)
    return problems


def problems(course: dict, registry) -> list[str]:
    """Every way the course could teach something that no longer works. Empty is good."""
    found = []
    ids = [row["id"] for row in course["lessons"]]
    if len(ids) != 10 or len(set(ids)) != 10:
        found.append(f"ten different mistakes, not {len(set(ids))}")
    for row in course["lessons"]:
        if not row.get("calls") or not row.get("wrong") or not row.get("look"):
            found.append(f"{row['id']}: needs what goes wrong, a call and what to look at")
        for one in row.get("calls", []):
            try:
                if one["tool"] not in registry._specs:
                    raise ValueError("there is no such tool")
                registry.prepare_arguments(one["tool"], one["arguments"])
                inside = _cl_problems(one["arguments"]["lines"], registry) if one["tool"] == "neyvia.cl" else []
                if inside:
                    raise ValueError("; ".join(inside))
            except Exception as error:  # noqa: BLE001 - any refusal means an agent copying this call would be refused too
                found.append(f"{row['id']}: {one['tool']}: {error}")
    return found


def written(course: dict) -> dict | None:
    """The chapter as the manuals hold it now."""
    manual = json.loads((REPO / "manuals" / f"{course['chapter']['manual']}.manual.json").read_text(encoding="utf-8"))
    return manual["chapters"].get(course["chapter"]["id"])


def write(course: dict) -> list[str]:
    """Put the chapter in the manual's CL source and compile it, touching no other chapter's lines."""
    from .cl.manuals import cl_to_manual, manual_to_cl
    owner, name = course["chapter"]["manual"], course["chapter"]["id"]
    source, artifact = REPO / "manuals" / "cl" / f"{owner}.cl", REPO / "manuals" / f"{owner}.manual.json"
    raw, compiled = source.read_bytes(), artifact.read_bytes()
    text = raw.decode("utf-8").replace("\r\n", "\n")
    manual = cl_to_manual(text)
    expected = {**manual, "chapters": dict(sorted({**manual["chapters"], name: chapter(course)}.items()))}
    start = f"L {owner}.{name} v1"
    alone = manual_to_cl({**manual, "chapters": {name: chapter(course)}})
    section = alone[alone.index(start):].rstrip("\n") + "\n"
    header = re.search(r"^-- @manual (.*)$", text, re.M)
    meta = json.loads(header.group(1))
    meta["chapters"] = dict(sorted({**meta["chapters"], name: {"title": course["chapter"]["title"]}}.items()))
    text = text[:header.start(1)] + json.dumps(meta, ensure_ascii=False, separators=(",", ":")) + text[header.end(1):]
    old = text.find("\n" + start) + 1
    if old:
        following = text.find(f"\nL {owner}.", old)
        text = text[:old] + section + (text[following + 1:] if following >= 0 else "")
    else:
        text = text.rstrip("\n") + "\n" + section
    if cl_to_manual(text) != expected:
        raise ValueError("the chapter does not survive the manual compiler")
    ends = lambda before: "\r\n" if b"\r\n" in before else "\n"
    source.write_text(text, encoding="utf-8", newline=ends(raw))
    artifact.write_text(json.dumps(expected, indent=2, ensure_ascii=False) + "\n", encoding="utf-8", newline=ends(compiled))
    return [str(source), str(artifact)]


def main() -> int:
    import tempfile
    from .native_tools import NativeToolRegistry
    course = load()
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as root:
        found = problems(course, NativeToolRegistry(Path(root)))
    if not found and "--write" in sys.argv:
        print("\n".join(write(course)))
    if written(course) != chapter(course):
        found.append("the chapter is not what the list says: run python -m grant_agent.agent_course --write")
    print("\n".join(found) or f"{len(course['lessons'])} mistakes, every call fits today's tools")
    return 1 if found else 0


if __name__ == "__main__":
    raise SystemExit(main())
