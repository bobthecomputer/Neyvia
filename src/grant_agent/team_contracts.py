"""Offline contracts for neyvia.team.* (no model calls) and the local frame check a 'local' role runs."""
from __future__ import annotations

import tempfile
import threading
import time
from pathlib import Path

from . import team_room as room


# ------------------------------------------------------------------------------------------------ frame check
def frame_findings(folder: Path, artifact: dict) -> list[dict]:
    """Plain pixel checks on one artifact's frames: blank frames, stalled motion, the effect cut by the frame edge,
    and a loop seam (the last frame far from the first). Returns findings bound to a frame number."""
    from PIL import Image, ImageChops, ImageStat
    shots = [c for c in artifact.get("captures") or [] if not c.get("sheet") and not c.get("extra")]
    frames = []
    for capture in shots:
        try:
            frames.append((capture.get("frame"), Image.open(Path(folder) / capture["file"]).convert("RGB")))
        except Exception:  # noqa: BLE001
            continue
    sequence = _full_sequence(artifact)
    findings: list[dict] = []
    for frame, image in frames:
        if not _visible(image):
            findings.append({"frame": frame, "check": "blank", "text": f"frame {frame} is blank (nothing visible)."})
            continue
        edge = _edge_share(image)
        if edge > 0.18:
            findings.append({"frame": frame, "check": "edge", "text": f"frame {frame}: the effect touches the frame edge on "
                                                                     f"{edge:.0%} of the border; keep it inside the frame."})
    for (fa, a), (fb, b) in zip(frames, frames[1:]):
        if fa == fb:
            continue
        diff = sum(ImageStat.Stat(ImageChops.difference(a, b)).mean) / 3
        if diff < 0.4:
            findings.append({"frame": fb, "check": "stall", "text": f"frames {fa} and {fb} are the same picture: the motion stalls."})
    if len(sequence) >= 4:
        # The real last frame against the real first. Dim frames stay in: comparing only the frames bright enough to
        # pass a filter measured a jump across the whole dissolve (19 Nov run: "38%" on a loop with no pop).
        def mean_diff(x, y):
            return sum(ImageStat.Stat(ImageChops.difference(x, y)).mean) / 3
        adjacent = sorted(mean_diff(x, y) for x, y in zip(sequence, sequence[1:]))
        mean_typical = adjacent[len(adjacent) // 2]
        mean_seam = mean_diff(sequence[-1], sequence[0])
        seen = [_visible(im) for im in sequence]
        centres = [_centre(im) if ok else None for im, ok in zip(sequence, seen)]
        steps = sorted(_dist(a, b) for a, b in zip(centres, centres[1:]) if a and b)
        typical = steps[len(steps) // 2] if steps else 0.0
        seam = _dist(centres[-1], centres[0]) if centres[-1] and centres[0] else 0.0
        if (steps and seam > max(3 * typical, 0.08)) or (mean_typical > 0.3 and mean_seam > 3 * mean_typical and mean_seam > 6):
            findings.append({"frame": len(sequence), "check": "seam",
                             "text": f"loop seam: from the last frame back to the first the effect jumps "
                                     f"{seam:.0%} of the frame (a normal step is {typical:.0%}), so the loop pops."})
    for _, image in frames:
        image.close()
    for image in sequence:
        image.close()
    return findings


def _visible(image) -> bool:
    """Something stands out from the background: the brightest pixel well above the frame's median. A dark frame with
    one small glint is not blank (a spread test called those blank)."""
    from PIL import ImageStat
    grey = image.convert("L")
    return grey.getextrema()[1] - ImageStat.Stat(grey).median[0] >= 24


def _centre(image) -> tuple[float, float]:
    grey = image.convert("L")
    px = grey.load()
    w, h = grey.size
    total = sx = sy = 0.0
    for y in range(0, h, 2):
        for x in range(0, w, 2):
            v = px[x, y]
            if v > 60:
                total += v
                sx += x * v
                sy += y * v
    return (sx / total / w, sy / total / h) if total else (0.5, 0.5)


def _dist(a, b) -> float:
    return ((a[0] - b[0]) ** 2 + (a[1] - b[1]) ** 2) ** 0.5


def _full_sequence(artifact: dict) -> list:
    from PIL import Image
    path = Path(str(artifact.get("path") or ""))
    out = []
    try:
        if path.is_file() and path.suffix.lower() in room.ANIMATED:
            with Image.open(path) as image:
                for index in range(min(getattr(image, "n_frames", 1), 240)):
                    image.seek(index)
                    out.append(image.convert("RGB").resize((160, 90)))
        elif path.is_dir():
            for item in sorted(p for p in path.iterdir() if p.suffix.lower() in room.IMAGE)[:240]:
                with Image.open(item) as image:
                    out.append(image.convert("RGB").resize((160, 90)))
    except Exception:  # noqa: BLE001
        return []
    return out


def _edge_share(image) -> float:
    """Share of the border pixels that differ clearly from the frame's background (its corner colour)."""
    small = image.resize((160, 90))
    px = small.load()
    w, h = small.size
    corners = [px[0, 0], px[w - 1, 0], px[0, h - 1], px[w - 1, h - 1]]
    bg = tuple(sorted(c[i] for c in corners)[1] for i in range(3))
    border = [(x, 0) for x in range(w)] + [(x, h - 1) for x in range(w)] + [(0, y) for y in range(h)] + [(w - 1, y) for y in range(h)]
    lit = sum(1 for x, y in border if sum(abs(px[x, y][i] - bg[i]) for i in range(3)) > 90)
    return lit / len(border)


# ------------------------------------------------------------------------------------------------ contracts
class _Broker:
    def __init__(self):
        self.runs: dict[str, dict] = {}
        self.steers: list = []
        self.sends: list = []
        self.stops: list = []

    def latest_run(self, session):
        return self.runs.get(session)

    def steer(self, run_id, text, sender=None):
        self.steers.append((run_id, text))
        return {"lastSteer": {"delivery": "accepted"}}

    def send(self, session, text, request_id, options=None, **kw):
        self.sends.append((session, text))
        return {"runId": "r-" + session}

    def stop(self, run_id, **kw):
        self.stops.append(run_id)


def _gif(path: Path, frames: int, seam: bool = False) -> None:
    from PIL import Image, ImageDraw
    images = []
    for i in range(frames):
        image = Image.new("RGB", (320, 180), (10, 12, 14))
        draw = ImageDraw.Draw(image)
        x = 40 + int(200 * i / (frames - 1)) if seam else 40 + int(100 * abs((i / frames) * 2 - 1))
        draw.ellipse((x, 60, x + 60, 120), fill=(250, 200, 80))
        images.append(image)
    images[0].save(path, save_all=True, append_images=images[1:], duration=40, loop=0)


def contracts() -> dict:
    from .team_tools import deliver, member_route
    rows: list[dict] = []

    def check(name, ok, detail=""):
        rows.append({"contract": name, "passed": bool(ok), "detail": str(detail)[:300]})

    with tempfile.TemporaryDirectory(prefix="neyvia-team-check-") as folder:
        root = Path(folder)
        team = room.create(root, "Make a two-second sword slash loop", title="Sword check",
                           roles=[{"role": "director", "model": "fable"}, {"role": "builder", "model": "gpt-6.1-sol", "task": "first pass"},
                                  {"role": "detail", "model": "opus"}, {"role": "critic", "model": "local"}], owner_chat="chat-owner")
        tid = team["id"]
        for role, chat in (("director", "chat-D"), ("builder", "chat-B"), ("detail", "chat-T")):
            room.bind_member(root, tid, role, {"kind": "chat", "sessionId": chat})
        room.bind_member(root, tid, "critic", {"kind": "local"})
        gif = root / "slash.gif"
        _gif(gif, 24)
        team, pushes = room.post(root, tid, "builder", artifact={"path": str(gif), "title": "slash v1"})
        heard = sorted(p["role"] for p in pushes)
        shots = team["artifacts"][-1]["captures"]
        check("route.artifact-by-subscription", heard == ["critic", "detail", "director"], heard)
        check("captures.gif-frames-and-sheet", len([c for c in shots if not c.get("sheet")]) == room.FRAMES_PER_ARTIFACT
              and shots[0].get("sheet") and all((room.team_dir(root, tid) / "captures" / c["file"]).is_file() for c in shots)
              and all(c["file"].startswith("a1-") for c in shots), [c["file"] for c in shots][:3])
        team, pushes = room.post(root, tid, "critic", note={"to": "builder", "kind": "change", "text": "trail too thick",
                                                            "artifactId": "a1", "frame": 7})
        note = team["notes"][-1]
        check("note.bound-to-frame-and-addressee", [p["role"] for p in pushes] == ["builder"] and note["artifactId"] == "a1"
              and note["frame"] == 7 and note["state"] == "open", (pushes, note))
        try:
            room.post(root, tid, "critic", note={"to": "builder", "text": "x", "artifactId": "a99"})
            bad = False
        except ValueError:
            bad = True
        check("note.unknown-artifact-refused", bad)
        team, pushes = room.post(root, tid, "detail", note={"kind": "question", "text": "glow colour?"})
        check("question.defaults-to-director", [p["role"] for p in pushes] == ["director"] and team["notes"][-1]["to"] == "director", pushes)
        # coalescing: three items for one role within the debounce window become one push
        sent: list = []
        courier = room.Courier(root, lambda t, r, text: sent.append((r, text)) or "steered", debounce=0.3)
        _, p1 = room.post(root, tid, "critic", note={"to": "builder", "text": "one", "artifactId": "a1", "frame": 1})
        _, p2 = room.post(root, tid, "critic", note={"to": "builder", "text": "two", "artifactId": "a1", "frame": 2})
        _, p3 = room.post(root, tid, "director", note={"to": "builder", "kind": "keep", "text": "three"})
        for p in (p1, p2, p3):
            courier.queue(tid, p)
        time.sleep(0.8)
        builder_pushes = [s for s in sent if s[0] == "builder"]
        check("courier.coalesces", len(builder_pushes) == 1 and builder_pushes[0][1].count("\n• ") == 3
              and len(builder_pushes[0][1]) <= 2000 and "neyvia.team.board" in builder_pushes[0][1], sent)
        # delivery: steer a working member, next turn for an idle one, never a stop
        broker = _Broker()
        broker.runs["chat-B"] = {"runId": "run-B", "state": "running", "canSteer": True}
        team = room.require(root, tid)
        how_working = deliver(None, team, "builder", "hello builder", broker=broker, sleep=lambda s: None)
        how_idle = deliver(None, team, "detail", "hello detail", broker=broker, sleep=lambda s: None)
        check("deliver.steers-working-and-queues-idle", how_working == "steered" and how_idle == "next-turn"
              and broker.steers == [("run-B", "hello builder")] and broker.sends[0][0] == "chat-T" and not broker.stops,
              (how_working, how_idle, broker.steers, broker.sends))
        # director redirect: new task supersedes the old one, reaches the builder now, nobody is stopped
        team, pushes = room.direct(root, tid, "director", assign=[{"role": "builder", "task": "make the arc faster"}],
                                   note={"to": "builder", "text": "lead the blade by two frames", "artifactId": "a1", "frame": 4},
                                   ledger={"progress": True, "next": "builder", "why": "arc late"})
        old = [t for t in team["tasks"] if t["role"] == "builder"]
        text = room.push_text(team, "builder", [p["item"] for p in pushes if p["role"] == "builder"])
        check("direct.redirects-without-stop", old[0]["state"] == "superseded" and old[-1]["state"] == "open"
              and [p["role"] for p in pushes] == ["builder"] and "redirects (now)" in text and "frame 4" in text
              and not broker.stops, text)
        # replaces: a detail pass makes v2 of the same line; the board shows the newest per line
        frames = root / "frames"
        frames.mkdir()
        from PIL import Image, ImageDraw
        for i in range(10):
            image = Image.new("RGB", (320, 180), (8, 8, 8))
            ImageDraw.Draw(image).rectangle((20 + i * 20, 70, 60 + i * 20, 110), fill=(120, 220, 255))
            image.save(frames / f"f{i:03d}.png")
        team, _ = room.post(root, tid, "detail", artifact={"path": str(frames), "title": "slash v2", "replaces": "a1"},
                            resolve=["n1"])
        view = room.board(team, "builder")
        check("replaces.newest-per-line-and-resolve", [a["id"] for a in view["latestArtifacts"]] == ["a2"]
              and team["artifacts"][-1]["version"] == 2 and team["notes"][0]["state"] == "done"
              and team["notes"][0]["resolvedWith"] == "a2", view["latestArtifacts"])
        # local frame check: a blank frame and a loop seam are found and bound to frames
        blank = root / "blank"
        blank.mkdir()
        for i in range(8):
            image = Image.new("RGB", (320, 180), (0, 0, 0))
            if i != 3:
                ImageDraw.Draw(image).ellipse((30 + i * 30, 60, 90 + i * 30, 120), fill=(255, 180, 60))
            image.save(blank / f"f{i:03d}.png")
        team, _ = room.post(root, tid, "builder", artifact={"path": str(blank), "title": "seam test"})
        art = team["artifacts"][-1]
        found = frame_findings(room.team_dir(root, tid) / "captures", art)
        kinds = {f["check"] for f in found}
        check("local-check.blank-and-seam", {"blank", "seam"} <= kinds and all(f.get("frame") for f in found), found)
        # concurrency: two posts at once get different ids and two revisions
        before = room.require(root, tid)["rev"]
        errors = []

        def poster(role):
            try:
                room.post(root, tid, role, note={"to": "director", "kind": "idea", "text": role})
            except Exception as exc:  # noqa: BLE001
                errors.append(exc)
        threads = [threading.Thread(target=poster, args=(r,)) for r in ("builder", "detail", "critic", "builder")]
        [t.start() for t in threads]
        [t.join() for t in threads]
        after = room.require(root, tid)
        ids = [n["id"] for n in after["notes"]]
        check("writes.serialised", not errors and after["rev"] == before + 4 and len(ids) == len(set(ids)), (errors, after["rev"], before))
        # routes: friendly model names map to the right chat kinds
        routes = {m: member_route(m) for m in ("fable", "gpt-6.1-sol", "opencode-go:glm-5.3", "self", "local", "open",
                                              "neyvia-agent|openai-codex|gpt-6.2-astra")}
        check("models.any-harness", routes["fable"]["agent"] == "claude-code" and routes["gpt-6.1-sol"]["model"] == "neyvia-agent|openai-codex|gpt-6.1-sol"
              and routes["opencode-go:glm-5.3"]["model"] == "neyvia-agent|opencode-go|glm-5.3" and routes["self"]["kind"] == "self"
              and routes["local"]["kind"] == "local" and routes["open"]["kind"] == "open"
              and routes["neyvia-agent|openai-codex|gpt-6.2-astra"]["agent"] == "neyvia", routes)
        # finished teams take no new work
        room.finish(root, tid, "director", "done", "a2")
        try:
            room.post(root, tid, "builder", note={"text": "late"})
            late = False
        except ValueError:
            late = True
        check("finished.refuses-new-work", late and room.require(root, tid)["state"] == "done")
        events = (room.team_dir(root, tid) / "events.jsonl").read_text(encoding="utf-8").strip().splitlines()
        check("events.append-only", len(events) >= 15 and '"kind": "finished"' in events[-1], len(events))
        # a member linked under a pending id is reached at its real chat once a run names it
        pb = _Broker()
        pending_id = "external:neyvia:pc:pending%3Atm-x-builder"
        pb.runs[pending_id] = {"sessionId": "external:neyvia:pc:conversation_real", "state": "completed", "runId": "r9"}
        fake = {"id": "tm-x", "roles": {"builder": {"member": {"kind": "chat", "sessionId": pending_id}}}}
        how = deliver(None, fake, "builder", "[Team] hello", broker=pb, sleep=lambda s: None)
        check("deliver.pending-id-uses-real-chat", how == "next-turn" and pb.sends and pb.sends[-1][0].endswith("conversation_real"), pb.sends)
        # images passed as captures= sit beside the frames pulled from the file, never instead of them
        extra_png = root / "own-sheet.png"
        from PIL import Image as _Image
        _Image.new("RGB", (64, 36), (40, 40, 40)).save(extra_png)
        shots, _why = room.make_captures(root, tid, "a99", str(gif), [str(extra_png)])
        frames_only = [c for c in shots if not c.get("sheet") and not c.get("extra")]
        check("captures.given-images-are-extras", len(frames_only) == room.FRAMES_PER_ARTIFACT
              and sum(1 for c in shots if c.get("extra")) == 1 and shots[0].get("sheet"), [c["file"] for c in shots][:4])
        # a pack session inside a live Neyvia chat of the same harness is that chat; anything else keeps the pack id
        from types import SimpleNamespace
        from .team_tools import _host_chat
        from .ui_command_bus import bus_for
        from .neyvia_agentview import AGENT_CLIENT
        pack = "external:neyvia:pc:mod_" + "a" * 32
        host = "external:claude-code:pc:host-1"
        bus_for(root).put("harnessModOrigins", {"mod_" + "a" * 32: {"parentRun": "run-host"}})
        hb = _Broker()
        hb.get_run = lambda run: {"sessionId": host} if run == "run-host" else {}
        hb.runs[host] = {"app": "claude-code", "state": "running"}
        service = SimpleNamespace(bus=SimpleNamespace(root=root))
        token = AGENT_CLIENT.set({"app": "claude-code"})
        try:
            same = _host_chat(service, hb, pack)
            hb.runs[host] = {"app": "claude-code", "state": "completed"}
            ended = _host_chat(service, hb, pack)
        finally:
            AGENT_CLIENT.reset(token)
        token = AGENT_CLIENT.set({"app": "codex"})
        try:
            hb.runs[host] = {"app": "claude-code", "state": "running"}
            other = _host_chat(service, hb, pack)
        finally:
            AGENT_CLIENT.reset(token)
        check("caller.pack-session-is-host-chat", same == host and ended == pack and other == pack
              and _host_chat(service, hb, host) == host, [same, ended, other])
    passed = all(r["passed"] for r in rows)
    return {"ok": passed, "passed": passed, "contracts": rows, "modelCalls": 0}
