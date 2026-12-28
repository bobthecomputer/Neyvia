"""Two calls someone would really write for a layer: the first thing help(layer) shows.

LINES holds the ones written by hand. Every other layer gets its plainest read and its plainest change with values that
suit each argument's name; the contract ``cl.help-opens-with-real-calls`` checks every line against the live schemas.
"""
from __future__ import annotations

import json

from jsonschema import Draft202012Validator

LINES = {
    "atlas": ('atlas.look(question="How should a match end?")', 'atlas.scout(query="find empty spots in a field of ideas")'),
    "attention": ('attention.list()', 'do attention.raise(source="render", id="take-3", state="needs_you", title="Pick a take", detail="Two takes fit the cut")'),
    "cua": ('cua.windows()', 'do cua.start_session(app="notepad")'),
    "dictation": ('dictation.status()', 'do dictation.transcribe(path="media/memo.wav")'),
    "documents": ('documents.check(path="docs/report.docx")', 'do documents.build(path="docs/report.docx")'),
    "feelings": ('feelings.report()', 'do feelings.record(notes=[{"tool": "files.move", "kind": "confusing", "words": "It took source, not from"}])'),
    "gameart": ('gameart.check(kind="pixel", image="art/knight.png")', 'do gameart.cutout(image="art/knight.png", out="out/knight.png")'),
    "job": ('job.list()', 'do job.progress(id="job-12", note="Scene 3 of 8 rendered")'),
    "ladder": ('ladder(id="scan")',),
    "message": ('do message(to="Trailer chat", text="The new cut is in out/trailer.mp4")',),
    "needs": ('needs(needs="turn a logo into an animated intro")',),
    "nightshift": ('nightshift.tasks()', 'do nightshift.create(prompt="Fix the failing import check, then run it again")'),
    "notify": ('do notify(title="Render done", text="out/trailer.mp4 is ready")',),
    "pane": ('pane.state()', 'do pane.show(kind="file", target="docs/plan.md")'),
    "plan": ('do plan.update(plan=[{"step": "Fix the import", "status": "in_progress"}])',),
    "rea": ('rea.inspect(path="bin/game.exe")', 'do rea.evidence_export(path="out/evidence.json")'),
    "scroll": ('scroll.state()', 'do scroll.import(paths=["notes/lecture-3.pdf"])'),
    "texture": ('texture.list()', 'do texture.make(out="out/steel", age=0.6, climate="sea")'),
    "timer": ('timer.list()', 'do timer.start(id="render", label="Render the trailer", targetSeconds=600)'),
    "video": ('video.inspect(path="media/take1.mp4")', 'do video.new(project="C:/work/trailer")'),
    "agents": ('agents.overview()', 'do message(to="Trailer chat", text="The new cut is in out/trailer.mp4")'),
    "artifact": ('artifact.list()', 'do artifact.publish(path="out/report.html", title="Weekly report")'),
    "browser": ('browser.open(url="https://example.com")', 'web.click(e1)'),
    "files": ('files.list(path="docs")', 'do files.move(source="docs/old-plan.md", to="docs/archive/old-plan.md")'),
    "helper": ('helper.list()', 'do helper.start(brief="Read src/billing.py and list its bugs with line numbers", title="Billing bugs")'),
    "image": ('image.state()', 'do image.open(source="art/hero.png")'),
    "notes": ('notes.search(query="invoice")', 'do notes.write(path="Ideas.md", body="New idea #cl", mode="append")'),
    "terminal": ('terminal.exec(command="git status --short")', 'do terminal.exec(command="python scripts/build.py", timeoutSeconds=300)'),
    "workspace": ('workspace.read(path="src/app.py", startLine=40, endLine=90)',
                  'do workspace.write(path="docs/plan.md", content="# Plan")'),
}

# What an argument of this name usually holds. A name that is not here (and has no enum) makes a tool a poor example.
VALUES = {
    "path": "docs/plan.md", "project": "C:/work/shop", "out": "out/result.png", "file": "media/song.wav", "text": "The build is green",
    "name": "Weekly report", "url": "https://example.com", "query": "invoice", "reason": "It failed twice on the same step",
    "goal": "Ship the settings page", "question": "Which file sets the theme?", "prompt": "a paper boat on a wet street, photo",
    "folder": "docs", "brief": "Read src/billing.py and list its bugs", "title": "Weekly report", "video": "media/take1.mp4",
    "projectPath": "C:/work/shop", "content": "# Plan", "image": "art/hero.png", "message": "Is the render done?",
    "to": "docs/archive/plan.md", "from": "docs/plan.md", "source": "docs/plan.md", "input": "media/take1.mp4",
    "area": "ui", "chapter": "overview", "command": "git status --short", "summary": "The page loads in 1.2 s",
    "idea": "Let the map redraw itself", "report": "The page loads in 1.2 s.", "task": "Fix the login form",
    "request": "Fix the login form", "intent": "Fix the login form", "document": "docs/plan.docx", "script": "scripts/build.py",
    "label": "Before", "seconds": 5, "start": 0, "duration": 2, "page": 1, "on": True, "subject": "billing",
    "key": "theme", "items": None, "evidence": None, "files": ["src/app.py"], "paths": ["src/app.py"], "images": ["art/hero.png"],
    "scene": None, "tool": "workspace.read", "manual": "workspace", "symbol": "load_settings", "pattern": "TODO", "topic": "billing",
    "outputDir": "out", "app": "notepad", "surface": "chat", "why": "It failed twice on the same step", "artifact": "out/report.html",
}
# Ids a person never invents: a call that needs one comes after every call that does not.
IDS = {"id": "", "workId": "work-12", "sessionId": "chat-7", "runId": "run-12", "tabId": "tab-1", "batchId": "marks-3", "gameId": "game-1",
       "experimentId": "experiment-4", "environmentId": "env-2", "requestId": "ask-1", "teamId": "team-1", "target": "art/hero.png",
       "arguments": {}, "failure": "ImportError: no module named billing", "domain": "games", "document": "docs/plan.md"}
READS = ("list", "state", "status", "search", "overview", "read", "inspect", "observe", "catalog", "get", "check")


def _fill(schema, layer):
    """(ids it needs, arguments) with a natural value for every required field, or None when one has none. A tool that
    requires nothing but takes something says the first thing it takes: do notify() would be legal and useless."""
    fields, needed = schema.get("properties", {}), schema.get("required", [])
    fits = {"string": str, "integer": int, "number": (int, float), "boolean": bool, "array": list, "object": dict}

    def natural(key):
        field = fields.get(key, {})
        value = field["enum"][0] if field.get("enum") else VALUES.get(key, IDS.get(key))
        value = layer + "-1" if value == "" else value
        kinds = field["type"] if isinstance(field.get("type"), list) else [field.get("type")]
        return value if value is not None and any(isinstance(value, fits.get(kind, ())) for kind in kinds) else None

    args = {key: natural(key) for key in needed}
    if any(value is None for value in args.values()):
        return None
    if not needed:
        args = dict([(key, natural(key)) for key in fields if key in VALUES and natural(key) is not None][:1])
    if not Draft202012Validator(schema).is_valid(args):
        return None
    return sum(key in IDS for key in args), args


def _written(name, args):
    return name + "(" + ", ".join(("source" if key == "from" else key) + "=" + json.dumps(value, ensure_ascii=False)
                                  for key, value in args.items()) + ")"


def lines(host, layer):
    """Up to two calls for this layer, the plainest read first, then the plainest change."""
    if layer in LINES:
        return [line for line in LINES[layer] if line.removeprefix("do ").split("(", 1)[0] in host.tools or layer == "browser"]
    reads, changes = [], []
    for order, name in enumerate(host.tools):
        if host.layer(name) != layer:
            continue
        filled = _fill(host._schema(name), layer)
        if filled is None or len(filled[1]) > 4:
            continue
        (ids, args), verb = filled, name.rsplit(".", 1)[-1]
        if host.readonly(name, args):
            reads.append((ids, READS.index(verb) if verb in READS else len(READS), len(args), order, _written(name, args)))
        else:
            changes.append((ids, len(args) == 0, len(args), order, "do " + _written(name, args)))
    found = [row[-1] for row in sorted(reads)[:1] + sorted(changes)[:1]]
    return found if len(found) == 2 else found + [row[-1] for row in sorted(reads)[1:2]]
