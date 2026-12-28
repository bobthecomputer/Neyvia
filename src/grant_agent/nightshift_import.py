"""Bring in a list of tasks: Neyvia's own form (``- [ ] K1 · Codex · needs: none · What to do``), or one task on each line."""
from __future__ import annotations

import hashlib
import os
import re
from pathlib import Path, PureWindowsPath


# "needs:" may be left out. Text under such a line, up to the next one, belongs to its task.
ROW = re.compile(r"^- \[([ xX])\]\s*(?:\*\*)?([A-Z]\d+)\s*·\s*([^·\n*]+?)\s*(?:\*\*)?\s*·\s*(?:[Nn]eeds:\s*([^*·\n]+)(?:\*\*)?\s*·?\s*)?(.*)$", re.MULTILINE)
WINDOWS_FOLDER = re.compile(r"`([A-Za-z]:[\\/][^`\n]+)`")
OTHER_FOLDER = re.compile(r"`((?:~|/)[^`\n]*)`")
BULLET = re.compile(r"^(?:[-*•+]\s+|\d{1,3}[.)]\s+)?(?:\[([ xX])\]\s*|([☐☑✓✔])\s*)?")
MAX_LINES = 200


def _folder(prompt):
    """The folder a line names in backticks. A file is not one, and a path of a Mac or Linux counts only when that folder is
    here: neither is `/deploy` in a sentence."""
    for match in WINDOWS_FOLDER.finditer(prompt):
        named = match.group(1)
        if Path(named).is_dir() or not (PureWindowsPath(named).suffix or Path(named).is_file()):
            return named
    for match in OTHER_FOLDER.finditer(prompt):
        if (match.group(1).startswith("~") or os.name != "nt") and Path(match.group(1)).expanduser().is_dir():
            return str(Path(match.group(1)).expanduser())
    return None


def parse_board(text):
    text = text.split("## TASKS", 1)[-1].split("## HANDOFF", 1)[0]
    matches = list(ROW.finditer(text))
    rows = []
    for index, match in enumerate(matches):
        checked, identity, owner, prerequisites, first = match.groups()
        tail = text[match.end():matches[index + 1].start() if index + 1 < len(matches) else len(text)]
        tail = re.split(r"\n[^\S\n]*(?:#{1,6}\s|---)", tail, maxsplit=1)[0].strip()
        prompt = (first + ("\n" + tail if tail else "")).strip()
        needs = re.findall(r"[A-Z]\d+", prerequisites or "")
        title = re.search(r"\*([^*]+)\*", first)
        rows.append({"id": identity, "owner": owner, "needs": needs, "prompt": prompt,
                     "title": title.group(1) if title else prompt[:100], "checked": checked.lower() == "x",
                     "folder": _folder(prompt)})
    return rows or _plain_lines(text)


def _plain_lines(text):
    """An ordinary list: every line that says something is a task. The same line brought in twice is the same task."""
    rows, fenced = {}, False
    for line in text.splitlines():
        line = line.strip()
        if line.startswith("```"):
            fenced = not fenced
            continue
        mark = BULLET.match(line)
        words = line[mark.end():].strip()
        if fenced or re.match(r"#{1,6}\s", line) or not re.search(r"\w", words):
            continue
        identity = "list-" + hashlib.sha256(words.encode("utf-8")).hexdigest()[:12]
        ticked = (mark.group(1) or "").lower() == "x" or (mark.group(2) or "☐") != "☐"
        row = rows.setdefault(identity, {"id": identity, "owner": None, "needs": [], "prompt": words, "title": words[:100],
                                         "checked": ticked, "folder": _folder(words)})
        row["checked"] = row["checked"] and ticked  # ticked once and written down again: it is to be done again
    if len(rows) > MAX_LINES:
        raise ValueError(f"This list has {len(rows)} lines. Bring in up to {MAX_LINES} at a time.")
    return list(rows.values())


def _read(service, value):
    from .neyvia_workspace_tools import workspace_for
    path = workspace_for(service.root).safe_path(value, allow_live=True)
    if path.suffix.lower() not in {".md", ".markdown", ".txt"}:
        raise ValueError("Choose a text file that ends in .md or .txt.")
    try:
        if path.stat().st_size > 2 * 1024 * 1024:
            raise ValueError("This file is too long. Bring in a list of up to 2 MB.")
        return path.read_text(encoding="utf-8-sig")
    except FileNotFoundError:
        raise ValueError(f"There is no file at {value}. Check its name and folder.") from None
    except UnicodeDecodeError:
        raise ValueError("This file could not be read as text. Save it as plain text (UTF-8) and try again.") from None
    except OSError:
        raise ValueError(f"The file {value} could not be opened.") from None


def import_board(service, body):
    text = body.get("text")
    if text is None:
        text = _read(service, body["path"])
    if not isinstance(text, str) or len(text.encode("utf-8")) > 2 * 1024 * 1024:
        raise ValueError("This list is too long. Bring in up to 2 MB of text.")
    rows = parse_board(text)
    if not rows:
        raise ValueError("No tasks found. Put one task on each line.")
    ticked = {row["id"] for row in rows if row["checked"]}
    if body.get("ticked") != "keep":  # a line the person ticked is done: it is not brought in, and nothing waits for it
        rows = [{**row, "needs": [need for need in row["needs"] if need not in ticked]} for row in rows if row["id"] not in ticked]
        if not rows:
            raise ValueError("Every line of this list is ticked, so there is nothing to bring in.")
    twice = next((row["id"] for index, row in enumerate(rows) if row["id"] in {other["id"] for other in rows[:index]}), None)
    if twice:
        raise ValueError(f"Two tasks on this list are called {twice}. Give each its own name.")
    imported, defaults = [], body.get("defaults") or {}
    with service.lock:
        saved = {task["id"]: task for task in service.tasks()}
        existing = [row["id"] for row in rows if row["id"] in saved]
        rows = [row for row in rows if row["id"] not in saved]
        for row in rows:
            named = row["folder"]
            row["folder"] = (body.get("folders") or {}).get(row["id"]) or named or body.get("folder") or defaults.get("folder")
            if named and row["folder"] == named and not Path(named).is_dir():
                raise ValueError(f"“{row['title']}” names the folder {named}, which is not on this computer. Change that line and try again.")
        graph = {**saved, **{row["id"]: row for row in rows}}
        visited = set()
        def visit(identity, stack):
            if identity not in graph:
                raise ValueError(f"{stack[-1]} waits for {identity}, which is not on this list.")
            if identity in stack:
                raise ValueError(f"{identity} and {stack[-1]} wait for each other, so neither can start.")
            if identity not in visited:
                for need in graph[identity]["needs"]:
                    visit(need, [*stack, identity])
                visited.add(identity)
        for row in rows:
            visit(row["id"], [])
        from .chat_sharing import cannot_run
        for row in [] if defaults.get("harness") else rows:
            clash = cannot_run({"Codex": "codex", "Claude": "claude-code"}.get(row["owner"], ""), defaults.get("model"))
            if clash:  # one model was chosen for every line, but this line names its own agent
                raise ValueError(f"“{row['title']}” is for {row['owner']}. {clash} Or leave the model empty: then each line uses its agent's usual one.")
        prepared = [service.prepare({**defaults, **row}) for row in rows]  # without a folder each gets a private one, like a typed task
        import json
        from .ui_command_bus import now
        with service.connect() as db:
            for task in prepared:
                db.execute("INSERT INTO tasks(id,body,status,folder,updated) VALUES(?,?,?,?,?)",
                           (task["id"], json.dumps(task), "waiting", os.path.normcase(task["folder"]), now()))
                imported.append(task["id"])
        for identity in imported:
            service.emit(identity)
    # A source checkbox alone is not fresh, verified execution evidence.
    from .nightshift_board import page
    return {"imported": imported, "existing": existing, "skipped": [] if body.get("ticked") == "keep" else sorted(ticked), "tasks": page(service)["tasks"],
            "note": "Imported dormant. Tick with typed evidence and explicitly start selected IDs."}
