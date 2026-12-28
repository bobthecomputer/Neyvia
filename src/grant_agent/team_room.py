"""Team: agents working live together in named roles on one shared board (neyvia.team.*).

A team is one goal, a few roles (director, builder, detail, critic, or any name) and one board every member sees.
Any role can be filled by any chat: a native Neyvia chat on GPT, a Claude Code chat on Opus or Fable, OpenCode, a
pack chat that joins, or the chat that started the team itself. LAYA can fill a checking role with no model calls.

Why it is better than one chat watching another and sending messages:

- One board, not many threads. Goal, who does what, the newest artifacts with their captures, open notes and the
  director's notes live in one record (``.neyvia/teams/<id>/team.json``) with a revision number. Members read the
  slice that concerns their role, so nobody re-reads transcripts.
- Hand-offs are structured. A note says who it is for, what kind it is (change, keep, question, answer, idea) and
  which artifact and frame it is about; an artifact carries its file and its captures (frames pulled from a GIF or
  video, a page rendered, or the images given). Notes close when someone resolves them.
- Nobody polls. Every write goes to the roles that subscribe to it (pub/sub by role, after MetaGPT): an artifact to
  the director, detail and critic roles; a note to its addressee; a direction to the roles it names. The engine
  pushes one short line per role into that member's chat: mid-turn when the chat is working (steer, never stop),
  else as its next turn. Several writes inside ``DEBOUNCE`` seconds go out as one push.
- The director redirects without stopping anyone. ``direct`` changes the goal, a role's task or the ledger (after
  Magentic-One's progress ledger: done, progress, stalls, next) and reaches the named roles mid-turn.
- Paul watches it in the chat that started the team: a live Team card (UI bus event ``team.changed``) shows roles,
  the newest captures (they open in the preview pane), open notes and the director's notes.

Records are append-only events plus one current state file, written atomically under a per-team lock.
"""
from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import threading
import time
import uuid
from pathlib import Path
from typing import Any, Callable

SCHEMA = "neyvia.team.v1"
DEFAULT_ROLES = ("director", "builder", "detail", "critic")
NOTE_KINDS = ("change", "keep", "question", "answer", "idea")
STATES = ("starting", "working", "waiting", "blocked", "done", "failed", "idle")
IMAGE = {".png", ".jpg", ".jpeg", ".webp", ".bmp"}
ANIMATED = {".gif", ".apng"}
VIDEO = {".mp4", ".webm", ".mov", ".mkv", ".avi"}
PAGE = {".html", ".htm"}
FRAMES_PER_ARTIFACT = 6
DEBOUNCE = 2.0
MAX_PUSH = 1900  # the chat transports take at most 2,000 characters per steer
ROLE_RE = re.compile(r"^[a-z][a-z0-9-]{0,31}$")
# What each role hears by default. Unlisted roles hear artifacts, directions and notes addressed to them.
HEARS = {
    "director": {"artifact", "question", "done", "blocked", "note"},
    "builder": {"direction", "note", "answer"},
    "detail": {"artifact", "direction", "note", "answer"},
    "critic": {"artifact", "direction", "note"},
}
ROLE_LABEL = {"director": "Director", "builder": "Main builder", "detail": "Detail pass", "critic": "Critic"}
ROLE_DUTY = {
    "director": "You set the direction. Keep the goal and each role's task current with neyvia.team.direct, look at "
                "every new artifact's captures, bind notes to an artifact and frame, answer questions, and say done "
                "only when the result meets the goal. Never stop a member; redirect with direct instead.",
    "builder": "You make the main thing. Post each working version with neyvia.team.post(artifact=...) as soon as it "
               "renders, with frames or a capture, then keep going. Fold director notes in as they arrive.",
    "detail": "You own the small things: timing, easing, colour, edges, glow, particles, polish. Work on the newest "
              "artifact, post your improved version with replaces= set, and say in a change note what you changed.",
    "critic": "You look hard at each new artifact's captures and post change or keep notes bound to the exact frame. "
              "Short, concrete, one issue per note.",
}

_locks: dict[str, threading.RLock] = {}
_locks_guard = threading.Lock()


def _now() -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%S", time.localtime()) + f".{int(time.time() * 1000) % 1000:03d}"


def _utc(local: str | None) -> str:
    """A stored local time (_now) as UTC ISO, for the card to match a team to its start call's timestamp."""
    try:
        stamp = time.mktime(time.strptime(str(local)[:19], "%Y-%m-%dT%H:%M:%S"))
    except (TypeError, ValueError):
        return ""
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(stamp))


def teams_dir(root: Path) -> Path:
    return Path(root) / ".neyvia" / "teams"


def team_dir(root: Path, team_id: str) -> Path:
    if not re.fullmatch(r"tm-[0-9a-f]{10}", str(team_id or "")):
        raise ValueError("teamId looks like tm-0123456789")
    return teams_dir(root) / team_id


def _lock(team_id: str) -> threading.RLock:
    with _locks_guard:
        return _locks.setdefault(team_id, threading.RLock())


def _write_json(path: Path, value: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + f".{os.getpid()}.{threading.get_ident()}.tmp")
    tmp.write_text(json.dumps(value, ensure_ascii=False, indent=1), encoding="utf-8")
    os.replace(tmp, path)


def load(root: Path, team_id: str) -> dict | None:
    path = team_dir(root, team_id) / "team.json"
    try:
        team = json.loads(path.read_text(encoding="utf-8"))
    except (FileNotFoundError, ValueError):
        return None
    return team if isinstance(team, dict) else None


def require(root: Path, team_id: str) -> dict:
    team = load(root, team_id)
    if team is None:
        raise ValueError(f"No team {team_id}; neyvia.team.board() without a teamId lists teams")
    return team


def recent(root: Path, limit: int = 12, chat: str = "") -> list[dict]:
    rows = []
    base = teams_dir(root)
    if not base.is_dir():
        return rows
    for folder in sorted(base.iterdir(), key=lambda p: p.stat().st_mtime, reverse=True):
        team = load(root, folder.name) if folder.name.startswith("tm-") else None
        if not team:
            continue
        if chat and chat != team.get("ownerChat") and chat not in {r.get("member", {}).get("sessionId") for r in team["roles"].values()}:
            continue
        rows.append({"teamId": team["id"], "title": team["title"], "goal": team["goal"][:200], "state": team["state"],
                     "rev": team["rev"], "roles": {k: _role_line(v) for k, v in team["roles"].items()},
                     "updatedAt": team.get("updatedAt"), "createdAt": team.get("createdAt"),
                     "createdAtUtc": _utc(team.get("createdAt")), "updatedAtUtc": _utc(team.get("updatedAt")),
                     "ownerChat": team.get("ownerChat")})
        if len(rows) >= limit:
            break
    return rows


def _role_line(role: dict) -> str:
    member = role.get("member") or {}
    who = role.get("modelLabel") or member.get("model") or member.get("kind") or "open"
    return f"{who} · {role.get('status', 'idle')}"


# ------------------------------------------------------------------------------------------------ the record
def create(root: Path, goal: str, *, title: str = "", roles: list[dict], owner_chat: str = "", folder: str = "") -> dict:
    goal = " ".join(str(goal or "").split())
    if not goal:
        raise ValueError("goal: say what the team makes and what good looks like")
    if not roles:
        roles = [{"role": "director"}, {"role": "builder"}]
    team_id = "tm-" + uuid.uuid4().hex[:10]
    table = {}
    for row in roles:
        name = str(row.get("role") or "").strip().lower()
        if not ROLE_RE.fullmatch(name):
            raise ValueError(f"role {name!r}: lower-case words like director, builder, detail, critic")
        if name in table:
            raise ValueError(f"role {name} is listed twice")
        table[name] = {"role": name, "label": row.get("label") or ROLE_LABEL.get(name, name.capitalize()),
                       "task": str(row.get("task") or row.get("brief") or "").strip()[:20000],
                       "hears": sorted(set(row.get("hears") or HEARS.get(name, {"artifact", "direction", "note"}))),
                       "model": row.get("model") or None, "agent": row.get("agent") or None,
                       "effort": row.get("effort") or None, "modelLabel": row.get("modelLabel") or row.get("model") or None,
                       "status": "idle", "doing": "", "member": None, "seenRev": 0, "pushes": 0, "posts": 0,
                       "updatedAt": _now()}
    if "director" not in table:
        raise ValueError("A team needs a director role (it may be this chat: self=true)")
    team = {"schema": SCHEMA, "id": team_id, "title": " ".join(str(title or goal[:60]).split())[:80], "goal": goal,
            "state": "active", "rev": 0, "ownerChat": owner_chat or None, "folder": folder or None,
            "createdAt": _now(), "updatedAt": _now(), "roles": table, "tasks": [], "artifacts": [], "notes": [],
            "directions": [], "ledger": {"done": False, "progress": True, "stalls": 0, "next": "", "why": ""},
            "deliveries": [], "metrics": {"posts": 0, "notes": 0, "changeNotes": 0, "directions": 0, "pushes": 0,
                                          "steered": 0, "queuedTurns": 0, "pushFailures": 0}}
    for name, role in table.items():
        if role["task"]:
            team["tasks"].append({"id": f"t{len(team['tasks']) + 1}", "role": name, "what": role["task"], "state": "open",
                                  "rev": 0})
    folder_path = teams_dir(root) / team_id
    (folder_path / "captures").mkdir(parents=True, exist_ok=True)
    _write_json(folder_path / "team.json", team)
    _event(root, team, "created", {"goal": goal, "roles": list(table)})
    return team


def _event(root: Path, team: dict, kind: str, data: dict) -> None:
    line = json.dumps({"rev": team["rev"], "at": _now(), "kind": kind, **data}, ensure_ascii=False)
    with open(team_dir(root, team["id"]) / "events.jsonl", "a", encoding="utf-8") as handle:
        handle.write(line + "\n")


def mutate(root: Path, team_id: str, change: Callable[[dict], dict | None], kind: str) -> tuple[dict, dict]:
    """Apply one change under the team lock: bump the revision, save, append the event. Returns (team, event)."""
    with _lock(team_id):
        team = require(root, team_id)
        if team["state"] != "active" and kind not in {"finished", "member", "status"}:
            raise ValueError(f"Team {team_id} is {team['state']}; start a new team")
        team["rev"] += 1
        event = change(team) or {}
        team["updatedAt"] = _now()
        _write_json(team_dir(root, team_id) / "team.json", team)
        _event(root, team, kind, event)
    return team, event


def bind_member(root: Path, team_id: str, role: str, member: dict) -> dict:
    def change(team):
        row = _role(team, role)
        row["member"] = {**(row.get("member") or {}), **{k: v for k, v in member.items() if v is not None}}
        row["status"] = member.get("status") or ("working" if member.get("sessionId") or member.get("kind") == "laya" else row["status"])
        row["updatedAt"] = _now()
        return {"role": role, "member": row["member"]}
    team, _ = mutate(root, team_id, change, "member")
    return team


def _role(team: dict, role: str) -> dict:
    row = team["roles"].get(str(role or "").lower())
    if row is None:
        raise ValueError(f"No role {role!r} in team {team['id']}; roles: {', '.join(team['roles'])}")
    return row


def role_of_chat(team: dict, chat: str) -> str | None:
    if not chat:
        return None
    for name, row in team["roles"].items():
        member = row.get("member") or {}
        if chat in {member.get("sessionId"), member.get("chat")}:
            return name
    return None


# ------------------------------------------------------------------------------------------------ captures
def make_captures(root: Path, team_id: str, artifact_id: str, path: str, given: list[str] | None = None,
                  frames: int = FRAMES_PER_ARTIFACT) -> tuple[list[dict], str]:
    """Copy or pull frames for one artifact into the team's captures folder. Returns (captures, why-none)."""
    out = team_dir(root, team_id) / "captures"
    out.mkdir(parents=True, exist_ok=True)
    captures: list[dict] = []
    why = ""
    sources = [Path(p) for p in (given or []) if p]
    source = Path(path) if path else None
    try:
        # Frames always come from the posted file itself, so the pane can loop it and notes bind to real frame numbers.
        # Images passed in captures= are kept as extras beside them (19 Nov run: a builder passed its own contact
        # sheet, and its version showed as one still). Only when the file gives no frames do they stand in as frames.
        if source and source.is_dir():
            images = sorted(p for p in source.iterdir() if p.suffix.lower() in IMAGE)
            picks = _spread(images, frames)
            for index, item in picks:
                captures += _copy_image(item, out, f"{artifact_id}-f{index + 1:03d}", index, frame=index + 1, of=len(images))
        elif source and source.is_file():
            suffix = source.suffix.lower()
            if suffix in IMAGE:
                captures += _copy_image(source, out, f"{artifact_id}-still", 0)
            elif suffix in ANIMATED:
                captures += _gif_frames(source, out, artifact_id, frames)
            elif suffix in VIDEO:
                captures += _video_frames(source, out, artifact_id, frames)
            elif suffix in PAGE:
                captures += _page_capture(source, out, artifact_id)
            else:
                why = f"no capture for {suffix or 'this'} files; pass captures=[image paths]"
        elif source:
            why = f"{source} does not exist"
        extras = [item for item in sources[:12] if item.is_file() and item.suffix.lower() in IMAGE | ANIMATED]
        pulled = bool(captures)
        for index, item in enumerate(extras):
            rows = _copy_image(item, out, f"{artifact_id}-c{index + 1}", index)
            captures += [{**row, "extra": True} for row in rows] if pulled else rows
        if extras and not pulled:
            why = ""
    except Exception as exc:  # noqa: BLE001 - an artifact without captures still posts, with the reason
        why = f"capture failed: {str(exc)[:200]}"
    framed = [c for c in captures if not c.get("extra")]
    if len(framed) > 1:
        sheet = _contact_sheet(out, artifact_id, framed)
        if sheet:
            captures.insert(0, sheet)
    if not captures and not why:
        why = "no frames found"
    return captures, why


def _spread(items: list, count: int) -> list[tuple[int, Any]]:
    if len(items) <= count:
        return list(enumerate(items))
    step = (len(items) - 1) / max(1, count - 1)
    picks = sorted({round(i * step) for i in range(count)})
    return [(i, items[i]) for i in picks]


def _copy_image(item: Path, out: Path, stem: str, index: int, *, frame: int | None = None, of: int | None = None) -> list[dict]:
    target = out / (stem + item.suffix.lower())
    shutil.copyfile(item, target)
    return [{"file": target.name, "frame": frame if frame is not None else index + 1, "of": of, "source": str(item)}]


def _gif_frames(source: Path, out: Path, artifact_id: str, count: int) -> list[dict]:
    from PIL import Image
    rows = []
    with Image.open(source) as image:
        total = getattr(image, "n_frames", 1)
        for index, frame_no in _spread(list(range(total)), count):
            image.seek(frame_no)
            target = out / f"{artifact_id}-f{frame_no + 1:03d}.png"
            image.convert("RGBA").save(target)
            rows.append({"file": target.name, "frame": frame_no + 1, "of": total, "source": str(source)})
    return rows


def _ffmpeg() -> str | None:
    return shutil.which("ffmpeg")


def _video_frames(source: Path, out: Path, artifact_id: str, count: int) -> list[dict]:
    ffmpeg = _ffmpeg()
    if not ffmpeg:
        raise RuntimeError("ffmpeg is not on PATH; pass captures=[frame images]")
    probe = subprocess.run([ffmpeg, "-hide_banner", "-i", str(source)], capture_output=True, text=True, encoding="utf-8", errors="replace",
                           creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0), timeout=30)
    match = re.search(r"Duration:\s*(\d+):(\d+):([\d.]+)", probe.stderr or "")
    seconds = (int(match.group(1)) * 3600 + int(match.group(2)) * 60 + float(match.group(3))) if match else 2.0
    fps_match = re.search(r"(?<![\d.])([\d.]+)\s*fps", probe.stderr or "")
    fps = float(fps_match.group(1)) if fps_match else 30.0
    rows = []
    for index in range(count):
        at = seconds * (index + 0.5) / count
        target = out / f"{artifact_id}-t{index + 1:02d}.png"
        subprocess.run([ffmpeg, "-hide_banner", "-loglevel", "error", "-y", "-ss", f"{at:.3f}", "-i", str(source),
                        "-frames:v", "1", str(target)], capture_output=True, timeout=60,
                       creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        if target.is_file():
            rows.append({"file": target.name, "frame": int(at * fps) + 1, "of": int(seconds * fps), "at": round(at, 3),
                         "source": str(source)})
    return rows


def _page_capture(source: Path, out: Path, artifact_id: str) -> list[dict]:
    """A page artifact (canvas or CSS animation) is rendered headless at several moments."""
    from .installed_browser import sync_playwright
    from .change_checks import _browser_path
    rows = []
    with sync_playwright() as play:
        browser = play.chromium.launch(headless=True, executable_path=_browser_path())
        try:
            page = browser.new_page(viewport={"width": 960, "height": 540})
            page.goto(source.resolve().as_uri())
            start = time.monotonic()
            for index, wait in enumerate((0.25, 0.5, 0.75, 1.0, 1.25, 1.5)):
                page.wait_for_timeout(max(0, int((wait - (time.monotonic() - start)) * 1000)))
                target = out / f"{artifact_id}-p{index + 1:02d}.png"
                page.screenshot(path=str(target))
                rows.append({"file": target.name, "frame": index + 1, "of": 6, "at": wait, "source": str(source)})
        finally:
            browser.close()
    return rows


def _contact_sheet(out: Path, artifact_id: str, captures: list[dict]) -> dict | None:
    try:
        from PIL import Image, ImageDraw
        images = [Image.open(out / row["file"]).convert("RGB") for row in captures[:12]]
        width = 320
        thumbs = [im.resize((width, max(1, int(im.height * width / im.width)))) for im in images]
        height = max(t.height for t in thumbs)
        cols = min(len(thumbs), 3 if len(thumbs) > 4 else len(thumbs))
        rows = (len(thumbs) + cols - 1) // cols
        sheet = Image.new("RGB", (cols * width + (cols + 1) * 6, rows * (height + 22) + 6), (14, 16, 15))
        draw = ImageDraw.Draw(sheet)
        for index, (thumb, row) in enumerate(zip(thumbs, captures)):
            x = 6 + (index % cols) * (width + 6)
            y = 6 + (index // cols) * (height + 22)
            sheet.paste(thumb, (x, y))
            draw.text((x + 4, y + height + 4), f"frame {row.get('frame')}" + (f"/{row['of']}" if row.get("of") else ""),
                      fill=(200, 230, 210))
        target = out / f"{artifact_id}-sheet.png"
        sheet.save(target)
        for im in images:
            im.close()
        return {"file": target.name, "frame": None, "sheet": True, "source": "contact sheet"}
    except Exception:  # noqa: BLE001 - no sheet, the frames still show
        return None


# ------------------------------------------------------------------------------------------------ writes
def post(root: Path, team_id: str, role: str, *, artifact: dict | None = None, note: dict | None = None,
         status: dict | None = None, resolve: list[str] | None = None) -> tuple[dict, list[dict]]:
    """One structured write by one role. Returns (team, pushes) where pushes are (role, item) to deliver."""
    if not (artifact or note or status or resolve):
        raise ValueError("Post an artifact, a note, a status or notes to resolve")
    team = require(root, team_id)
    _role(team, role)
    shots: tuple[list[dict], str] = ([], "")
    artifact_id = None
    if artifact:
        path = str(artifact.get("path") or "").strip()
        if not path and not artifact.get("captures"):
            raise ValueError("artifact: give its path (a file or a frames folder) and/or captures=[image paths]")
        pending = "pending-" + uuid.uuid4().hex[:8]  # the real id is given under the lock, then the files renamed
        shots = make_captures(root, team_id, pending, path, artifact.get("captures"))
    items: list[dict] = []

    def change(team):
        nonlocal artifact_id
        row = _role(team, role)
        row["posts"] += 1
        row["updatedAt"] = _now()
        team["metrics"]["posts"] += 1
        made = {"role": role}
        if artifact:
            artifact_id = f"a{len(team['artifacts']) + 1}"
            folder = team_dir(root, team_id) / "captures"
            for capture in shots[0]:
                fresh = capture["file"].replace(pending, artifact_id, 1)
                os.replace(folder / capture["file"], folder / fresh)
                capture["file"] = fresh
            replaces = artifact.get("replaces")
            if replaces and not any(a["id"] == replaces for a in team["artifacts"]):
                raise ValueError(f"replaces={replaces}: no such artifact")
            entry = {"id": artifact_id, "by": role, "title": " ".join(str(artifact.get("title") or Path(artifact.get("path") or "artifact").name).split())[:120],
                     "path": artifact.get("path") or None, "summary": " ".join(str(artifact.get("summary") or "").split())[:600],
                     "replaces": replaces or None, "captures": shots[0], "captureNote": shots[1] or None,
                     "version": 1 + sum(1 for a in team["artifacts"] if replaces and (a["id"] == replaces or a.get("replaces") == replaces)),
                     "rev": team["rev"], "at": _now()}
            team["artifacts"].append(entry)
            made["artifact"] = entry["id"]
            items.append({"kind": "artifact", "from": role, "to": None, "artifact": entry})
        if note:
            entry = _note(team, role, note)
            made["note"] = entry["id"]
            items.append({"kind": "question" if entry["kind"] == "question" else "answer" if entry["kind"] == "answer" else "note",
                          "from": role, "to": entry["to"], "note": entry})
        if status:
            state = str(status.get("state") or row["status"])
            if state not in STATES:
                raise ValueError(f"status.state is one of {', '.join(STATES)}")
            row["status"] = state
            row["doing"] = " ".join(str(status.get("doing") or row.get("doing") or "").split())[:200]
            made["status"] = state
            if state in {"done", "blocked"}:
                items.append({"kind": state, "from": role, "to": "director", "status": {"state": state, "doing": row["doing"]}})
        for note_id in resolve or []:
            found = next((n for n in team["notes"] if n["id"] == note_id), None)
            if not found:
                raise ValueError(f"resolve: no note {note_id}")
            found.update(state="done", resolvedBy=role, resolvedRev=team["rev"], resolvedWith=artifact_id)
            made.setdefault("resolved", []).append(note_id)
        return made

    team, _ = mutate(root, team_id, change, "post")
    return team, route(team, items)


def _note(team: dict, author: str, note: dict) -> dict:
    kind = str(note.get("kind") or "change")
    if kind not in NOTE_KINDS:
        raise ValueError(f"note.kind is one of {', '.join(NOTE_KINDS)}")
    text = " ".join(str(note.get("text") or "").split())
    if not text:
        raise ValueError("note.text: one concrete point")
    to = str(note.get("to") or ("director" if kind == "question" else "all")).lower()
    if to != "all":
        _role(team, to)
    artifact = note.get("artifactId") or note.get("artifact")
    if artifact and not any(a["id"] == artifact for a in team["artifacts"]):
        raise ValueError(f"note.artifactId={artifact}: no such artifact")
    reply_to = note.get("replyTo")
    if reply_to:
        asked = next((n for n in team["notes"] if n["id"] == reply_to), None)
        if not asked:
            raise ValueError(f"replyTo={reply_to}: no such note")
        if asked["kind"] == "question":
            asked.update(state="done", resolvedBy=author, resolvedRev=team["rev"])
    entry = {"id": f"n{len(team['notes']) + 1}", "from": author, "to": to, "kind": kind, "text": text[:20000],
             "artifactId": artifact or None, "frame": note.get("frame"), "region": note.get("region") or None,
             "replyTo": reply_to or None, "state": "open" if kind in {"change", "question"} else "info",
             "rev": team["rev"], "at": _now()}
    team["notes"].append(entry)
    team["metrics"]["notes"] += 1
    team["metrics"]["changeNotes"] += kind == "change"
    return entry


def direct(root: Path, team_id: str, by: str, *, goal: str = "", assign: list[dict] | None = None,
           note: dict | None = None, ledger: dict | None = None, now: bool = True) -> tuple[dict, list[dict]]:
    """The director (or the chat that owns the team) changes course; members hear it mid-turn and keep working."""
    items: list[dict] = []

    def change(team):
        made = {"by": by}
        team["metrics"]["directions"] += 1
        targets: set[str] = set()
        if goal:
            team["goal"] = " ".join(goal.split())
            made["goal"] = team["goal"]
            targets |= {r for r in team["roles"] if r != "director"}
        for row in assign or []:
            name = str(row.get("role") or "").lower()
            role = _role(team, name)
            what = " ".join(str(row.get("task") or "").split())
            if not what:
                raise ValueError("assign: each row needs role and task")
            for task in team["tasks"]:
                if task["role"] == name and task["state"] in {"open", "working"}:
                    task.update(state="superseded", supersededRev=team["rev"])
            task = {"id": f"t{len(team['tasks']) + 1}", "role": name, "what": what[:20000], "state": "open", "rev": team["rev"]}
            team["tasks"].append(task)
            role["task"] = task["what"]
            made.setdefault("assigned", []).append(task["id"])
            targets.add(name)
        if ledger:
            team["ledger"].update({k: ledger[k] for k in ("done", "progress", "next", "why") if k in ledger})
            team["ledger"]["stalls"] = 0 if team["ledger"].get("progress", True) else team["ledger"].get("stalls", 0) + 1
            made["ledger"] = dict(team["ledger"])
        entry = None
        if note:
            entry = _note(team, by, {**note, "kind": note.get("kind") or "change"})
            made["note"] = entry["id"]
            targets |= {entry["to"]} if entry["to"] != "all" else {r for r in team["roles"] if r != by}
        direction = {"id": f"d{len(team['directions']) + 1}", "by": by, "goal": made.get("goal"),
                     "assigned": made.get("assigned"), "note": entry["id"] if entry else None,
                     "ledger": made.get("ledger"), "now": bool(now), "rev": team["rev"], "at": _now()}
        team["directions"].append(direction)
        for target in sorted(targets - {by}):
            items.append({"kind": "direction", "from": by, "to": target, "direction": direction, "note": entry,
                          "task": next((t for t in reversed(team["tasks"]) if t["role"] == target and t["state"] == "open"), None),
                          "goal": made.get("goal"), "now": bool(now)})
        return made

    team, _ = mutate(root, team_id, change, "direct")
    return team, route(team, items)


def finish(root: Path, team_id: str, by: str, summary: str, artifact: str | None = None) -> tuple[dict, list[dict]]:
    def change(team):
        team["state"] = "done"
        team["summary"] = " ".join(str(summary or "").split())[:2000]
        team["final"] = artifact
        team["finishedAt"] = _now()
        team["finishedBy"] = by
        for row in team["roles"].values():  # a closed team shows nobody still working
            if row.get("status") in {"working", "starting", "waiting", "idle", "blocked"}:
                row["status"] = "done"
        return {"by": by, "final": artifact}
    team, _ = mutate(root, team_id, change, "finished")
    items = [{"kind": "finished", "from": by, "to": r, "summary": team["summary"]} for r in team["roles"] if r != by]
    return team, items


# ------------------------------------------------------------------------------------------------ routing
def route(team: dict, items: list[dict]) -> list[dict]:
    """Pub/sub by role: who should hear each item. Returns [{role, item}]."""
    out = []
    for item in items:
        kind = item["kind"]
        for name, row in team["roles"].items():
            if name == item.get("from"):
                continue
            to = item.get("to")
            addressed = to in {name, "all"}
            hears = set(row.get("hears") or ())
            if kind == "artifact":
                wanted = "artifact" in hears
            elif kind in {"note", "answer"}:
                wanted = addressed and ("note" in hears or kind in hears or to == name)
            elif kind == "question":
                wanted = to == name or (to == "all" and "question" in hears)
            elif kind in {"done", "blocked"}:
                wanted = to == name
            elif kind in {"direction", "finished"}:
                wanted = to == name
            else:
                wanted = addressed
            if wanted:
                out.append({"role": name, "item": item})
    return out


def push_text(team: dict, role: str, items: list[dict]) -> str:
    """One short line set for one member: what changed for them, and the one call that shows the board."""
    head = f"[Team \"{team['title']}\" · rev {team['rev']} · you are {role}]"
    lines = [head]
    for item in items:
        kind = item["kind"]
        who = item.get("from")
        if kind == "artifact":
            a = item["artifact"]
            shots = len([c for c in a.get("captures") or [] if not c.get("sheet")])
            lines.append(f"• {who} posted {a['id']} \"{a['title']}\"" + (f" (v{a['version']} of {a['replaces']})" if a.get("replaces") else "")
                         + f", {shots} capture{'s' if shots != 1 else ''}" + (f": {a['summary'][:160]}" if a.get("summary") else ""))
        elif kind in {"note", "question", "answer"}:
            n = item["note"]
            where = (f" on {n['artifactId']}" if n.get("artifactId") else "") + (f" frame {n['frame']}" if n.get("frame") else "")
            lines.append(f"• {who} → {n['to']} · {n['kind']} {n['id']}{where}: {n['text'][:300]}")
        elif kind == "direction":
            parts = []
            if item.get("goal"):
                parts.append(f"new goal: {item['goal'][:300]}")
            if item.get("task"):
                parts.append(f"your task {item['task']['id']}: {item['task']['what'][:400]}")
            if item.get("note"):
                n = item["note"]
                where = (f" on {n['artifactId']}" if n.get("artifactId") else "") + (f" frame {n['frame']}" if n.get("frame") else "")
                parts.append(f"note {n['id']}{where}: {n['text'][:300]}")
            lines.append(f"• {who} redirects" + (" (now)" if item.get("now") else " (after this step)") + ": " + "; ".join(parts))
        elif kind in {"done", "blocked"}:
            lines.append(f"• {who} is {kind}: {item['status'].get('doing') or ''}"[:300])
        elif kind == "finished":
            lines.append(f"• {who} closed the team: {item.get('summary', '')[:300]}. Finish your current step and stop.")
    tail = (f"Board: neyvia.team.board(teamId=\"{team['id']}\", role=\"{role}\"). Answer with neyvia.team.post; "
            "keep working, do not stop for this.")
    text = "\n".join(lines)
    if len(text) + len(tail) + 1 > MAX_PUSH:
        text = text[:MAX_PUSH - len(tail) - 5] + " …"
    return text + "\n" + tail


# ------------------------------------------------------------------------------------------------ the board
def board(team: dict, role: str | None = None, since: int = 0) -> dict:
    """The slice of the board one role needs (or everything for the owner)."""
    latest = []
    seen_lines = set()
    for artifact in reversed(team["artifacts"]):
        line = artifact.get("replaces") or artifact["id"]
        if line in seen_lines:
            continue
        seen_lines.add(line)
        latest.append(artifact)
        if len(latest) >= 6:
            break
    open_notes = [n for n in team["notes"] if n["state"] == "open" and (role is None or n["to"] in {role, "all"} or n["from"] == role)]
    tasks = [t for t in team["tasks"] if t["state"] in {"open", "working"}]
    you = None
    if role:
        row = _role(team, role)
        you = {"role": role, "label": row["label"], "task": row.get("task"), "status": row["status"],
               "duty": ROLE_DUTY.get(role, "Do your part, post what you make with captures, answer notes addressed to you.")}
    changes = []
    if since:
        changes = [n for n in team["notes"] if n["rev"] > since and (role is None or n["to"] in {role, "all"})]
        changes += [{"directionId": d["id"], **{k: d[k] for k in ("goal", "assigned", "note", "ledger") if d.get(k)}, "rev": d["rev"]}
                    for d in team["directions"] if d["rev"] > since]
        changes += [{"artifactId": a["id"], "by": a["by"], "title": a["title"], "rev": a["rev"]} for a in team["artifacts"] if a["rev"] > since]
    return {"ok": True, "teamId": team["id"], "title": team["title"], "goal": team["goal"], "state": team["state"],
            "rev": team["rev"], "you": you,
            "roles": [{"role": k, "label": v["label"], "model": v.get("modelLabel") or (v.get("member") or {}).get("model"),
                       "agent": v.get("agent") or (v.get("member") or {}).get("kind"), "status": v["status"],
                       "doing": v.get("doing") or "", "task": v.get("task") or "",
                       "chat": (v.get("member") or {}).get("sessionId"),
                       **({"why": v["member"]["why"]} if (v.get("member") or {}).get("why") else {})}
                      for k, v in team["roles"].items()],
            "tasks": tasks, "latestArtifacts": latest, "openNotes": open_notes[-20:],
            "directions": team["directions"][-5:], "ledger": team["ledger"], "changesSince": changes,
            "captureDir": None, "summary": team.get("summary"), "final": team.get("final"), "metrics": team["metrics"]}


def wait_for(root: Path, team_id: str, role: str | None, since: int, seconds: int) -> dict:
    """Long wait for harnesses that cannot take a push: returns when something for this role changed."""
    deadline = time.monotonic() + max(0, seconds)
    while True:
        team = require(root, team_id)
        view = board(team, role, since)
        if team["rev"] > since and (view["changesSince"] or role is None) or team["state"] != "active" or time.monotonic() >= deadline:
            return view
        time.sleep(1.0)


# ------------------------------------------------------------------------------------------------ delivery
class Courier:
    """Coalesces pushes per (team, role) for DEBOUNCE seconds, then hands one text to ``send(team, role, text)``."""

    def __init__(self, root: Path, send: Callable[[dict, str, str], str], debounce: float = DEBOUNCE):
        self.root = Path(root)
        self.send = send
        self.debounce = debounce
        self._pending: dict[tuple[str, str], list[dict]] = {}
        self._timers: dict[tuple[str, str], threading.Timer] = {}
        self._guard = threading.Lock()

    def queue(self, team_id: str, pushes: list[dict], immediate: bool = False) -> None:
        for push in pushes:
            key = (team_id, push["role"])
            with self._guard:
                self._pending.setdefault(key, []).append(push["item"])
                if key in self._timers:
                    continue
                timer = threading.Timer(0 if immediate else self.debounce, self._flush, args=(key,))
                timer.daemon = True
                self._timers[key] = timer
                timer.start()

    def flush_all(self) -> None:
        with self._guard:
            keys = list(self._timers)
            for key in keys:
                self._timers[key].cancel()
        for key in keys:
            self._flush(key)

    def _flush(self, key: tuple[str, str]) -> None:
        with self._guard:
            items = self._pending.pop(key, [])
            self._timers.pop(key, None)
        if not items:
            return
        team_id, role = key
        team = load(self.root, team_id)
        if not team:
            return
        text = push_text(team, role, items)
        try:
            how = self.send(team, role, text) or "none"
        except Exception as exc:  # noqa: BLE001 - a failed push is recorded on the board, never raised into a writer
            how = "failed: " + str(exc)[:200]
        record_push(self.root, team_id, role, how, len(items))


def record_push(root: Path, team_id: str, role: str, how: str, count: int) -> None:
    with _lock(team_id):
        team = load(root, team_id)
        if not team:
            return
        row = team["roles"].get(role)
        if row is not None:
            row["pushes"] += 1
            row["seenRev"] = team["rev"]
        metrics = team["metrics"]
        metrics["pushes"] += 1
        metrics["steered"] += how == "steered"
        metrics["queuedTurns"] += how in {"next-turn", "queued"}
        metrics["pushFailures"] += how.startswith("failed")
        team["deliveries"] = (team.get("deliveries") or [])[-60:] + [{"role": role, "how": how, "items": count,
                                                                          "rev": team["rev"], "at": _now()}]
        _write_json(team_dir(root, team_id) / "team.json", team)
