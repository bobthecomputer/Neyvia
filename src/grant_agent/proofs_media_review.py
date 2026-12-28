"""Executable contracts for the media review watcher (grant_agent.media_review).

The self-check makes small clips with ffmpeg's own generators, each carrying one known defect at a known time, runs
the real review on them (ffprobe, blackdetect, freezedetect, the 2 fps still/repeat scan, LAYA keyframe OCR,
Earshot measure, silencedetect) and checks every defect is found where it was put while the clean clip stays quiet.
Alerts are formatted and written locally only; the self-check never publishes to the running app. A rendered video
opens in Outputs as a video and is served in byte ranges (the quick look route the player reads).
"""
from __future__ import annotations

import io
import json
import subprocess
import time
from pathlib import Path
from urllib.parse import urlencode, urlparse

CONTRACTS = (
    "media-review.spec", "media-review.frames", "media-review.slideshow", "media-review.text",
    "media-review.audio", "media-review.clean", "media-review.receipt", "media-review.alert", "media-review.play",
    "media-review.deliver", "media-review.manual", "media-review.earshot-home", "media-review.earshot-make",
    "media-review.large-metadata", "media-review.eyes-whole-video",
)
NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)
FONT = "C\\:/Windows/Fonts/segoeui.ttf"


class _Handler:
    """Just enough of BaseHTTPRequestHandler to call a serve function and read what it sent."""

    def __init__(self, headers):
        self.headers, self.sent, self.status, self.wfile = dict(headers), {}, None, io.BytesIO()
        self.client_address = ("127.0.0.1", 0)

    def send_response(self, status, message=None):
        self.status = status

    def send_header(self, name, value):
        self.sent[name] = value

    def end_headers(self):
        pass

    def body(self):
        return self.wfile.getvalue()


class _FakeNeyvia:
    """A loopback stand-in for the app's two alert routes: the first Outputs publish answers late (as a publish that
    runs LAYA's change judge does), every request is recorded."""

    def __init__(self, slow_first=1.5):
        import threading
        from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
        seen, lock, state = [], threading.Lock(), {"slow": slow_first}

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def do_POST(self):
                body = json.loads(self.rfile.read(int(self.headers.get("Content-Length") or 0)) or b"{}")
                with lock:
                    seen.append((self.path, body))
                    delay, state["slow"] = (state["slow"], 0) if self.path == "/api/ui/outputs" else (0, state["slow"])
                time.sleep(delay)
                data = json.dumps({"ok": True, "id": "fake"}).encode()
                try:
                    self.send_response(200)
                    self.send_header("Content-Type", "application/json")
                    self.send_header("Content-Length", str(len(data)))
                    self.end_headers()
                    self.wfile.write(data)
                except OSError:
                    pass  # the client gave up waiting

        from .proof_ports import proof_port  # the gate admits only its assigned fixture ports
        self.server = ThreadingHTTPServer(("127.0.0.1", proof_port(48469)), Handler)
        self.origin = f"http://127.0.0.1:{self.server.server_address[1]}"
        self.seen = seen
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def close(self):
        self.server.shutdown()
        self.server.server_close()


def _require(condition, identity, message):
    if not condition:
        raise ValueError(f"Contract {identity}: {message}")


def _ffmpeg(*args):
    r = subprocess.run(["ffmpeg", "-hide_banner", "-v", "error", "-y", *args], capture_output=True, text=True,
                       timeout=300, creationflags=NO_WINDOW)
    if r.returncode:
        raise RuntimeError("ffmpeg: " + r.stderr[-300:])


def _video_args(out, fps=30):
    return ["-c:v", "libx264", "-preset", "ultrafast", "-crf", "18", "-pix_fmt", "yuv420p", "-r", str(fps), str(out)]


def make_media(folder):
    """Clips with known defects. Times are what the checks below expect."""
    folder = Path(folder)
    folder.mkdir(parents=True, exist_ok=True)
    m = {k: folder / f"{k}.mp4" for k in ("clean", "black", "slideshow", "edge", "beside", "letterbox")}
    m["audio"], m["quiet"] = folder / "audio.wav", folder / "quiet.wav"
    move = "testsrc2=size=640x360:rate=30"
    # clean: 12 s of motion and a steady -18 dBFS tone
    _ffmpeg("-f", "lavfi", "-i", f"{move}:duration=12", "-f", "lavfi", "-i", "sine=frequency=440:sample_rate=48000:duration=12",
            "-af", "volume=0.35", *_video_args(m["clean"])[:-1], "-c:a", "aac", "-b:a", "160k", str(m["clean"]))
    # black: motion 0-3 s, black 3-4.5 s, motion 4.5-7 s, a dark terminal with two lines of text 7-9 s, motion 9-10 s
    _ffmpeg("-f", "lavfi", "-i", f"{move}:duration=3", "-f", "lavfi", "-i", "color=black:size=640x360:rate=30:duration=1.5",
            "-f", "lavfi", "-i", f"{move}:duration=2.5", "-f", "lavfi", "-i", "color=c=0x0c0c0c:size=640x360:rate=30:duration=2",
            "-f", "lavfi", "-i", f"{move}:duration=1", "-filter_complex",
            f"[3]drawtext=fontfile='{FONT}':text='PS > python scripts/media_review_watch.py --file cut.mp4':fontsize=13:fontcolor=0xcccccc:x=8:y=10,"
            f"drawtext=fontfile='{FONT}':text='LAYA  reading the text in each keyframe':fontsize=13:fontcolor=0xcccccc:x=8:y=30[t];"
            "[0][1][2][t][4]concat=n=5:v=1:a=0", *_video_args(m["black"]))
    # slideshow: one picture 0-5 s, motion 5-8 s, the same picture again 8-13 s
    _ffmpeg("-f", "lavfi", "-i", "testsrc=size=640x360:rate=30:duration=1", "-frames:v", "1", str(folder / "still.png"))
    _ffmpeg("-loop", "1", "-t", "5", "-i", str(folder / "still.png"), "-f", "lavfi", "-i", f"mandelbrot=size=640x360:rate=30",
            "-loop", "1", "-t", "5", "-i", str(folder / "still.png"),
            "-filter_complex", "[0]fps=30,format=yuv420p[a];[1]trim=duration=3,setpts=PTS-STARTPTS,format=yuv420p[b];[2]fps=30,format=yuv420p[c];[a][b][c]concat=n=3:v=1:a=0",
            *_video_args(m["slideshow"]))
    # edge: a title running off the right edge (OCR drops the clipped word, so its line stops short of the edge)
    _ffmpeg("-f", "lavfi", "-i", "color=c=0x1d3b2a:size=1280x720:rate=30:duration=4",
            "-vf", f"drawtext=fontfile='{FONT}':text='Garden open day on Saturday':fontsize=96:fontcolor=white:x=w-600:y=300",
            *_video_args(m["edge"]))
    # beside: a label on a dark panel next to a photo-like picture that runs to the left edge; nothing is cut
    _ffmpeg("-f", "lavfi", "-i", "cellauto=size=640x720:rate=30:rule=110:random_fill_ratio=0.5", "-f", "lavfi",
            "-i", "color=c=0x13201a:size=640x720:rate=30", "-filter_complex",
            f"[0]format=gray,format=yuv420p,trim=duration=4[a];[1]trim=duration=4[b];[a][b]hstack=inputs=2,"
            f"drawtext=fontfile='{FONT}':text='New chat about Image Studio':fontsize=40:fontcolor=white:x=690:y=300",
            *_video_args(m["beside"]))
    # letterbox: a title on a scrim over a picture that ends 40 px before the frame edge, a flat dark bar after it (a
    # film shown inside a player); the bar differs from the picture but holds no stroke, so the title is not cut
    _ffmpeg("-f", "lavfi", "-i", "cellauto=size=1240x720:rate=30:rule=110:random_fill_ratio=0.5", "-f", "lavfi",
            "-i", "color=c=0x141414:size=40x720:rate=30", "-filter_complex",
            f"[0]format=gray,gblur=sigma=2,format=yuv420p,trim=duration=4[a];[1]trim=duration=4[b];[a][b]hstack=inputs=2,"
            f"drawbox=x=280:y=276:w=870:h=110:color=black@0.75:t=fill,"
            f"drawtext=fontfile='{FONT}':text='Garden open day on Saturday':fontsize=64:fontcolor=white:x=300:y=296",
            *_video_args(m["letterbox"]))
    # audio: a clipped tone 0-3 s, a silent hole 3-5.5 s, a clean tone 5.5-9 s
    _ffmpeg("-f", "lavfi", "-i", "aevalsrc='clip(1.6*sin(2*PI*440*t),-1,1)':s=48000:d=3", "-f", "lavfi", "-i", "anullsrc=r=48000:cl=mono:d=2.5",
            "-f", "lavfi", "-i", "sine=frequency=440:sample_rate=48000:duration=3.5",
            "-filter_complex", "[0]aformat=channel_layouts=mono[a];[2]volume=0.35[c];[a][1][c]concat=n=3:v=0:a=1", "-c:a", "pcm_s16le", str(m["audio"]))
    # quiet: a whole track at about -55 LUFS
    _ffmpeg("-f", "lavfi", "-i", "sine=frequency=440:sample_rate=48000:duration=6", "-af", "volume=0.002", "-c:a", "pcm_s16le", str(m["quiet"]))
    return m


def _checks(receipt, check):
    return [f for f in receipt["findings"] if f["check"] == check]


def _near(value, target, tolerance):
    return isinstance(value, (int, float)) and abs(value - target) <= tolerance


def self_check(root):
    from . import media_review as mr

    started = time.perf_counter()
    scratch = Path(root) / "media-review"
    out = scratch / "out"
    media = make_media(scratch / "media")
    checks, frontier = [], []

    def ok(identity, **facts):
        checks.append({"contract": identity, "ok": True, **facts})

    base = {"name": "self-check", "laya": False, "critique": False, "stillMaxS": 3.5, "repeatGapS": 3.0, "freezeMaxS": 2.0}

    # spec: a probe that misses the rule's size, frame rate, codec or duration is an error
    clean_meta = mr.probe(media["clean"])
    want = {"width": 1920, "height": 1080, "fps": 60, "vcodec": "h264", "acodec": "aac", "sampleRate": 48000, "minS": 45, "maxS": 125}
    found = []
    mr.check_spec(clean_meta, want, lambda level, check, message, at=None: found.append((level, check, message)))
    _require(any("1920" in m for _, _, m in found) and any("60" in m for _, _, m in found) and any("45" in m or "12.0" in m for _, _, m in found),
             "media-review.spec", f"size, frame rate and duration misses not all reported: {found}")
    _require(all(level == "error" for level, _, _ in found), "media-review.spec", "a spec miss must be an error")
    matched = []
    mr.check_spec(clean_meta, {**want, "width": 640, "height": 360, "fps": 30, "minS": 10, "maxS": 14},
                  lambda level, check, message, at=None: matched.append(message))
    _require(not matched, "media-review.spec", f"a matching spec still reported: {matched}")
    ok("media-review.spec", misses=len(found))

    # frames: a black gap and an exact freeze are found at their times
    black = mr.review(media["black"], {**base, "audio": False}, out)
    gaps = _checks(black, "black frames")
    _require(len(gaps) == 1 and _near(gaps[0]["at"], 3.0, 0.15), "media-review.frames", f"black gap at 3.0 s not found once: {gaps}")
    dark = black.get("darkWithContent", [])
    _require(any(_near(row["span"][0], 7.0, 0.2) for row in dark) and any(_near(a, 7.0, 0.2) for a, _ in black["blackSpans"]),
             "media-review.frames", f"the dark terminal with text at 7 s was not found dark and then cleared as content: {dark}")
    ok("media-review.frames", blackAt=gaps[0]["at"], darkTerminalAt=dark[0]["span"][0], lit=dark[0]["lit"])

    # slideshow: a held picture is a near-still and its return later is a repeated still
    show = mr.review(media["slideshow"], {**base, "audio": False}, out)
    still = _checks(show, "near-still") + _checks(show, "frozen frames")
    repeat = _checks(show, "repeated still")
    _require(any(_near(f["at"], 0.0, 0.6) for f in still) and any(_near(f["at"], 8.0, 0.6) for f in still),
             "media-review.slideshow", f"both 5 s holds not found: {still}")
    _require(any(_near(f["at"], 8.0, 0.6) for f in repeat), "media-review.slideshow", f"the picture's return at 8 s not found: {repeat}")
    _require(not any(1.0 < (f.get("at") or 0) < 7.5 for f in still), "media-review.slideshow", "the moving middle was called still")
    # a bookend: the rule names how near the start and the end an opening picture may return (a logo lockup and its end card)
    ends = mr.review(media["slideshow"], {**base, "audio": False, "bookendS": 5.5}, out)
    _require(not _checks(ends, "repeated still") and ends.get("bookends"), "media-review.slideshow",
             f"a return within the named bookend was still reported as a repeat: {_checks(ends, 'repeated still')} {ends.get('bookends')}")
    narrow = mr.review(media["slideshow"], {**base, "audio": False, "bookendS": 2.0}, out)
    _require(any(_near(f["at"], 8.0, 0.6) for f in _checks(narrow, "repeated still")), "media-review.slideshow",
             "a return outside the named bookend was excused")
    ok("media-review.slideshow", holds=len(still), repeats=len(repeat), bookends=len(ends["bookends"]))

    # text: LAYA keyframe OCR reports the title cut by the right edge
    edge = mr.review(media["edge"], {**base, "audio": False, "laya": True, "stillMaxS": 10, "freezeMaxS": 10}, out)
    cuts = _checks(edge, "edge cut")
    _require(cuts and all(f["level"] == "error" for f in cuts), "media-review.text", f"edge-cut title not reported: {edge.get('laya', {}).get('keyframeText')}")
    beside = mr.review(media["beside"], {**base, "audio": False, "laya": True, "stillMaxS": 10, "freezeMaxS": 10}, out)
    read = [line["text"] for k in beside.get("laya", {}).get("keyframeText", []) for line in k["lines"]]
    _require(any("Image" in t or "chat" in t for t in read), "media-review.text", f"the panel label was not read at all: {read}")
    _require(not _checks(beside, "edge cut"), "media-review.text",
             f"a label beside a picture that runs to the edge was called cut: {_checks(beside, 'edge cut')}")
    boxed = mr.review(media["letterbox"], {**base, "audio": False, "laya": True, "stillMaxS": 10, "freezeMaxS": 10}, out)
    read = [line["text"] for k in boxed.get("laya", {}).get("keyframeText", []) for line in k["lines"]]
    _require(any("Saturday" in t for t in read), "media-review.text", f"the letterboxed title was not read at all: {read}")
    _require(not _checks(boxed, "edge cut"), "media-review.text",
             f"a title over a picture that ends before a flat letterbox was called cut: {_checks(boxed, 'edge cut')}")
    ok("media-review.text", edgeCuts=[f["message"] for f in cuts][:2], besidePicture="not cut", letterboxed="not cut")

    # audio: clipping, a silent hole and an out-of-range loudness, each from decoded audio (Earshot measure, silencedetect)
    loud_rule = {**base, "frames": False, "audioRule": {"lufs": [-30.0, -6.0], "maxTruePeak": -1.0, "silenceMaxS": 1.0}}
    audio = mr.review(media["audio"], loud_rule, out)
    _require(audio.get("earshotMeasure", {}).get("error") is None, "media-review.audio", f"Earshot measure failed: {audio.get('earshotMeasure')}")
    _require(_checks(audio, "clipping"), "media-review.audio", f"clipped tone not reported: {audio['earshotMeasure']}")
    holes = _checks(audio, "silence")
    _require(any(_near(f.get("at"), 3.0, 0.2) for f in holes), "media-review.audio", f"silent hole at 3 s not found: {holes}")
    quiet = mr.review(media["quiet"], loud_rule, out)
    _require(_checks(quiet, "loudness"), "media-review.audio", f"a -55 LUFS track passed loudness: {quiet.get('earshotMeasure')}")
    ok("media-review.audio", truePeak=audio["earshotMeasure"].get("true_peak_dbtp"), quietLufs=quiet["earshotMeasure"].get("lufs"))

    # clean: moving picture and a steady tone raise nothing
    clean_rule = {**base, "audioRule": {"lufs": [-30.0, -6.0], "maxTruePeak": -1.0, "silenceMaxS": 1.0, "tailSilenceOkS": 0.5},
                  "spec": {"width": 640, "height": 360, "fps": 30, "vcodec": "h264", "acodec": "aac", "minS": 10, "maxS": 14}}
    clean = mr.review(media["clean"], clean_rule, out)
    _require(clean["ok"] and not clean["findings"], "media-review.clean", f"the clean clip raised findings: {clean['findings']}")
    ok("media-review.clean", reviewSeconds=clean.get("reviewSeconds"))

    # receipt: one review.json per file content, ok exactly when there is no error
    for r in (black, show, edge, audio, quiet, clean):
        saved = json.loads(Path(r["receipt"]).read_text(encoding="utf-8"))
        _require(saved["sha256"][:10] in Path(r["receipt"]).parent.name and saved["schema"] == "neyvia.media-review.v1",
                 "media-review.receipt", "the receipt is not keyed by the file's content")
        _require(saved["ok"] == (saved["errors"] == 0) and saved["errors"] == sum(f["level"] == "error" for f in saved["findings"]),
                 "media-review.receipt", "ok and the error count disagree with the findings")
    _require(Path(show["contactSheet"]).is_file(), "media-review.receipt", "no contact sheet for a video")
    ok("media-review.receipt", receipts=6)

    # alert: every finding is in the report with level, check and time; payloads carry the source the mod filters on
    row = mr.raise_alert(show, out, neyvia=None, publish=False, echo=False)
    report = Path(row["delivered"]["markdown"]).read_text(encoding="utf-8")
    problems, _, warnings = report.partition("## Warnings")
    for f in show["findings"]:
        _require(mr.finding_line(f) in (problems if f["level"] == "error" else warnings), "media-review.alert",
                 f"finding missing from the report, or under the wrong heading: {f}")
    _require("|---" not in report, "media-review.alert", "the report still needs a Markdown table extension")
    output, toast = mr.alert_payloads(show, Path(row["delivered"]["markdown"]))
    _require(output["args"]["kind"] == "report" and output["args"]["metadata"]["source"] == mr.SOURCE
             and toast["tool"] == "neyvia.notify" and toast["args"]["level"] == "error", "media-review.alert", "alert payloads changed shape")
    hook = (mr.REPO / "plugins/neyvia/hooks/media_review.ts").read_text(encoding="utf-8")
    _require(f"const SOURCE = '{mr.SOURCE}'" in hook, "media-review.alert", "the Claude Code mod filters on a different source")
    logged = [json.loads(x) for x in (out / "alerts.jsonl").read_text(encoding="utf-8").splitlines()]
    _require(logged and logged[-1]["sha256"] == show["sha256"] and "outputs" not in logged[-1]["delivered"],
             "media-review.alert", "local alert row missing, or the self-check published")
    ok("media-review.alert", findings=len(show["findings"]))

    # play: a rendered video opens in Outputs as a video and is served in byte ranges, so it plays and seeks
    from .neyvia_files_tools import serve_raw
    from .neyvia_panes import open_artifact
    film = Path(media["clean"]).resolve()
    opened = open_artifact(root, {"path": str(film)})
    _require(opened.get("kind") == "video", "media-review.play", f"a video output opens as {opened.get('kind')}: {opened.get('reason')}")
    whole = film.read_bytes()

    def fetch(headers):
        handler = _Handler(headers)
        serve_raw(root, handler, urlparse("/api/ui/files/raw?" + urlencode({"path": str(film)})))
        return handler

    part = fetch({"Range": "bytes=100-1099"})
    _require(part.status == 206 and part.sent.get("Content-Range") == f"bytes 100-1099/{len(whole)}" and part.body() == whole[100:1100]
             and part.sent.get("Content-Type") == "video/mp4", "media-review.play", f"range request answered {part.status} {part.sent}")
    tail = fetch({"Range": "bytes=-500"})
    _require(tail.status == 206 and tail.body() == whole[-500:], "media-review.play", "a suffix range did not return the last bytes")
    full = fetch({})
    _require(full.status == 200 and full.body() == whole and full.sent.get("Accept-Ranges") == "bytes", "media-review.play",
             "a plain request did not return the whole video")
    note = film.with_suffix(".txt")
    note.write_text("not media", encoding="utf-8")
    try:
        serve_raw(root, _Handler({}), urlparse("/api/ui/files/raw?" + urlencode({"path": str(note)})))
        refused = False
    except ValueError:
        refused = True
    _require(refused, "media-review.play", "quick look must still refuse files that are not images, PDFs or videos")
    ok("media-review.play", bytes=len(whole), rangeStatus=part.status)

    # deliver: a late reply is retried with a longer wait, a dead service queues the alert, the next sweep delivers it,
    # and every review writes its own report file (a rewritten file would be judged as a changed version first)
    lane = scratch / "deliver"
    lane.mkdir(parents=True, exist_ok=True)
    fake = _FakeNeyvia(slow_first=1.5)
    try:
        row = mr.raise_alert(show, lane, mr.Neyvia(fake.origin), publish=True, echo=False, waits=(0.6, 4))
        publishes = [b for path, b in fake.seen if path == "/api/ui/outputs"]
        _require(row["delivered"]["outputs"] and row["delivered"]["toast"] and len(publishes) == 2
                 and publishes[0]["args"]["requestId"] == publishes[1]["args"]["requestId"] and "queued" not in row["delivered"],
                 "media-review.deliver", f"a late Outputs reply is retried with the same requestId: {row['delivered']}, {len(publishes)} publishes")
        again = mr.raise_alert({**show, "reviewedAt": "2099-01-01T00:00:00+00:00"}, lane, mr.Neyvia(fake.origin), publish=True, echo=False, waits=(4,))
        _require(again["delivered"]["markdown"] != row["delivered"]["markdown"], "media-review.deliver",
                 "a re-review rewrote the previous report file instead of writing its own")
        class _DownNeyvia(mr.Neyvia):
            """A service that is down: every post is refused, as a closed port refuses it (the gate admits no spare port)."""

            def post(self, route, body, timeout=20):
                raise ConnectionRefusedError(10061, "No connection could be made because the target machine actively refused it")
        lost = mr.raise_alert(show, lane, _DownNeyvia(fake.origin), publish=True, echo=False, waits=(0.5,))
        queue = lane / "undelivered.jsonl"
        _require(lost["delivered"].get("queued") == ["output", "toast"] and queue.is_file() and len(queue.read_text(encoding="utf-8").splitlines()) == 1,
                 "media-review.deliver", f"an alert the service never received is not queued: {lost['delivered']}")
        before = len(fake.seen)
        landed = mr.redeliver(lane, mr.Neyvia(fake.origin), waits=(4,))
        sent = fake.seen[before:]
        _require(len(landed) == 1 and queue.read_text(encoding="utf-8") == "" and {path for path, _ in sent} >= {"/api/ui/outputs", "/api/ui/claude-code/mod/tool"},
                 "media-review.deliver", f"the queued alert was not redelivered: landed {landed}, sent {[path for path, _ in sent]}")
        logged = [json.loads(x) for x in (lane / "alerts.jsonl").read_text(encoding="utf-8").splitlines()]
        _require(logged[-1].get("redelivered") is True and logged[-1]["sha256"] == show["sha256"], "media-review.deliver",
                 "a redelivered alert leaves no row in alerts.jsonl")
    finally:
        fake.close()
    ok("media-review.deliver", publishes=len(publishes), queued=lost["delivered"]["queued"])

    # manual: the media-review manual's own checks observe a real review through the neyvia.media.* tools
    from .manual_check_proof import require
    tools = scratch / "tools"
    tools.mkdir(parents=True, exist_ok=True)
    config = tools / "watch.json"
    clip = {**base, "name": "clip", "globs": [str(media["clean"].parent / "*.mp4")], "audioRule": clean_rule["audioRule"], "spec": clean_rule["spec"]}
    config.write_text(json.dumps({"name": "self-check", "outDir": str(tools / "out"), "publish": False, "rules": [clip]}), encoding="utf-8")
    proven = []
    for name in ("slideshow", "clean"):
        inputs = {"path": str(media[name]), "config": str(config)}
        reviewed = mr.call(None, "media.review", inputs)
        read = mr.call(None, "media.receipt", {"config": str(config), "sha256": reviewed["sha256"]})
        args = {"config": str(config), "sha256": reviewed["sha256"]}
        results = {"reviewed": reviewed}
        _require(read["ok"] and (reviewed["alert"] is None) == (not reviewed["findings"]), "media-review.manual",
                 f"{name}: a review with findings raised no alert, or a clean one did: {reviewed.get('alert')}")
        proven.append(require("media-review", "overview", "receipt-saved", read, inputs=inputs, results=results, tool="neyvia.media.receipt",
                              args=args, misses=[{**read, "errors": read["errors"] + 1}, {**read, "passed": not read["passed"]},
                                                 {**read, "sha256": "0" * 64}]))
        proven.append(require("media-review", "overview", "alerted", read, inputs=inputs, results=results, tool="neyvia.media.receipt",
                              args=args, misses=[{**read, "errors": 2, "alerts": []}] if name == "clean" else [{**read, "alerts": []}]))
    missing = mr.call(None, "media.receipt", {"config": str(config), "sha256": "f" * 64})
    _require(missing.get("ok") is False and missing.get("status") == "missing", "media-review.manual", f"an unknown review read back: {missing}")
    ok("media-review.manual", checks=[row["check"] for row in proven])

    # large-metadata: an MP4 with sound and metadata far over 16 KB is still registered in Outputs
    ok("media-review.large-metadata", **large_metadata_check(scratch / "large-metadata", media["clean"]))

    # eyes-whole-video: every frame of a clip longer than the old prefix is looked at, in a child process
    ok("media-review.eyes-whole-video", **whole_video_check(scratch / "eyes-whole-video"))

    # earshot-home: a sealed release finds the Earshot installed beside it, 1.0 first, the old venv as a said fallback
    ok("media-review.earshot-home", **earshot_home_check(scratch / "earshot-home"))
    # earshot-make: Earshot 1.0 makes and builds sounds, each listened to; the soundcraft manual's checks hold on them
    ok("media-review.earshot-make", **earshot_make_check(scratch / "earshot-make"))

    frontier.append("Publishing to the running app itself is exercised by the watcher's real runs; the self-check posts only to "
                    "a loopback stand-in of the two alert routes, never to the live service.")
    frontier.append("Earshot critique (cuts with sound, final loudness) and the GPU semantic timeline are not asserted; "
                    "they are advisory and the GPU pass is blocked while dictation holds the GPU.")
    return {"ok": True, "contracts": sorted({c["contract"] for c in checks}), "checks": checks,
            "elapsedMs": round((time.perf_counter() - started) * 1000, 1), "frontier": frontier}


def large_metadata_check(folder, film):
    """Publish a real MP4 with sound and 40 KB of metadata through the workspace's artifact.publish; the row keeps
    what fits, the whole metadata is saved beside it, and a long ears verdict is bounded."""
    import shutil
    from types import SimpleNamespace
    from .neyvia_workspace_tools import workspace_for
    from .sfx_review import EARS_METADATA_BYTES, bounded_ears
    folder = Path(folder).resolve()
    if folder.exists():
        shutil.rmtree(folder)
    (folder / "renders").mkdir(parents=True)
    target = folder / "renders/cut.mp4"
    shutil.copy2(film, target)
    shots = [{"shot": i, "note": "Shot %d: the title lands on the beat and holds for reading." % i, "beats": list(range(20))} for i in range(300)]
    metadata = {"source": "trailer-builder", "episode": "ep4", "shots": shots}
    size = len(json.dumps(metadata, sort_keys=True).encode())
    _require(size > 32768, "media-review.large-metadata", f"the fixture metadata is only {size} bytes")
    service = workspace_for(folder, SimpleNamespace(root=folder))
    try:
        published = service.call("artifact.publish", {"path": str(target), "kind": "file", "metadata": metadata,
                                                     "requestId": "large-metadata-1"})
        again = service.call("artifact.publish", {"path": str(target), "kind": "file", "metadata": metadata,
                                                 "requestId": "large-metadata-1"})
    finally:
        service.closed.set()
    row = (published or {}).get("artifact") or {}
    kept = row.get("metadata") or {}
    _require(published.get("ok") is not False and row.get("id"), "media-review.large-metadata", f"the MP4 was not registered: {published}")
    _require(len(json.dumps(kept, sort_keys=True).encode()) <= 16384, "media-review.large-metadata", "the row still holds more than 16 KB")
    saved = Path(kept.get("metadataFile") or folder / "missing")
    whole = json.loads(saved.read_text(encoding="utf-8")) if saved.is_file() else {}
    # The saved object is the caller's metadata plus the ears verdict publication adds for media with sound.
    _require({k: v for k, v in whole.items() if k not in ("ears", "soundState")} == metadata
             and kept.get("metadataBytes") == len(json.dumps(whole, sort_keys=True).encode()),
             "media-review.large-metadata", f"the whole metadata was not saved beside the row: {kept}")
    _require(kept.get("source") == "trailer-builder" and "shots" in kept.get("metadataTrimmed", []), "media-review.large-metadata",
             f"the row lost the key readers filter on, or did not say what moved to the file: {sorted(kept)}")
    _require(kept.get("ears", {}).get("listened") is True, "media-review.large-metadata", "the video's sound was not listened to")
    _require((again.get("artifact") or {}).get("id") == row["id"], "media-review.large-metadata", "a retry with the same requestId made a second row")
    many = [{"check": "ears.click", "kind": "broken", "where": str(target), "value": 0.3, "limit": 0.18, "medium": "sound", "at": i * 0.25,
             "message": "An abrupt waveform discontinuity makes a click or pop."} for i in range(400)]
    report = {"ok": False, "listened": True, "summary": "400 broken, 0 unusual, loudness on target", "findings": many,
              "cl": "400 broken\n" + "\n".join(f"F ears.click kind:broken medium:sound at:{f['at']:g} where:\"{target}\" value:0.3 limit:0.18" for f in many),
              "card": {"title": "Listening report", "report": "comparison", "id": "ears-x", "dismissible": True,
                       "ui": [{"type": "text", "text": "400 broken"}, {"type": "audio", "src": str(target), "label": "cut.mp4",
                                                                       "marks": [{"at": f["at"], "label": "Click"} for f in many]}]}}
    bounded = bounded_ears(report)
    _require(len(json.dumps(bounded, ensure_ascii=False, sort_keys=True).encode()) <= EARS_METADATA_BYTES and bounded["trimmed"]
             and bounded["findings"] == 400 and "more findings" in bounded.get("cl", ""), "media-review.large-metadata",
             "a 400-finding ears verdict was not bounded with a count of what was left out")
    return {"metadataBytes": size, "rowBytes": len(json.dumps(kept, sort_keys=True).encode()), "earsBoundedTo": EARS_METADATA_BYTES}


def whole_video_check(folder):
    """eyes.check looks at every frame of a video longer than the old decode prefix: a single black frame at 33.3 s
    of a 40 s clip is found, the whole clip is reported observed, the decoding runs in a child process (the caller's
    memory does not grow), and a time budget that ends early says which second it stopped at."""
    import shutil
    import psutil
    from .eyes import check
    from .motion_review import ffmpeg, review_video
    from .perception_video import decode
    folder = Path(folder).resolve()
    if folder.exists():
        shutil.rmtree(folder)
    folder.mkdir(parents=True)
    film = folder / "late-black.mp4"
    made = subprocess.run([ffmpeg(), "-nostdin", "-v", "error", "-y", "-f", "lavfi", "-i", "testsrc2=size=640x360:rate=30:duration=40",
                           "-vf", "drawbox=x=0:y=0:w=iw:h=ih:color=black:t=fill:enable='eq(n,1000)'", "-c:v", "libx264",
                           "-pix_fmt", "yuv420p", "-crf", "18", str(film)], capture_output=True, timeout=180, creationflags=NO_WINDOW)
    _require(made.returncode == 0 and film.is_file(), "media-review.eyes-whole-video", "the 40 s fixture could not be made")
    prefix = decode(film, timeout=60)
    reach = float(prefix["times"][-1])
    _require(not prefix["complete"] and reach < 33.0, "media-review.eyes-whole-video",
             f"the fixture does not reach past the old prefix decoder ({reach:.1f} s): it would not prove anything")
    del prefix
    me = psutil.Process()
    before = me.memory_info().private if hasattr(me.memory_info(), "private") else me.memory_info().rss
    began = time.perf_counter()
    seen = check(str(film))
    seconds = round(time.perf_counter() - began, 1)
    after = me.memory_info().private if hasattr(me.memory_info(), "private") else me.memory_info().rss
    blanks = [f["at"] for f in seen["findings"] if f["check"] == "blank-frame"]
    _require(any(_near(at, 33.333, 0.05) for at in blanks), "media-review.eyes-whole-video", f"the black frame at 33.3 s was not found: {blanks}")
    _require(seen.get("wholeVideo") is True and seen.get("frames") == 1200 and _near(seen.get("observedSeconds", 0), 39.97, 0.05)
             and not any("budget" in u or "unchecked" in u for u in seen["unknown"]), "media-review.eyes-whole-video",
             f"the whole clip was not reported observed: frames {seen.get('frames')}, unknown {seen['unknown']}")
    grew = (after - before) / 2**20
    _require(grew < 64, "media-review.eyes-whole-video", f"the caller's memory grew {grew:.0f} MB: decoding did not stay in the child")
    cut = review_video(film, seconds=2.0)
    _require(cut.get("wholeVideo") is False and cut["complete"] is False and any("Decode time budget" in u and "unchecked" in u for u in cut["unknown"]),
             "media-review.eyes-whole-video", f"a stopped pass was not reported as stopped: {cut['unknown']}")
    return {"oldPrefixReachedS": round(reach, 2), "frames": seen["frames"], "blackFrameAt": blanks, "seconds": seconds,
            "callerMemoryGrewMB": round(grew, 1), "stoppedPassSays": next(u for u in cut["unknown"] if "budget" in u)}


def earshot_home_check(folder):
    """Run earshot_home from a copy laid out like a sealed release, in a fresh interpreter, against stand-in installs."""
    import shutil
    import sys
    from . import earshot_home
    workspace = Path(folder) / "ws"
    if workspace.exists():
        shutil.rmtree(workspace)
    code = workspace / ".agent_control/releases/20990101-000000/backend/src/grant_agent"
    code.mkdir(parents=True)
    (code / "__init__.py").write_text("", encoding="utf-8")
    shutil.copy2(earshot_home.__file__, code / "earshot_home.py")
    scripts = "Scripts/python.exe" if sys.platform == "win32" else "bin/python"
    install = workspace / ".agent_control/earshot"

    def look(root=None):
        env = {k: v for k, v in __import__("os").environ.items() if k != "NEYVIA_EARSHOT_HOME"}
        probe = ("import json, sys; sys.path.insert(0, sys.argv[1]); from grant_agent.earshot_home import find; "
                 "print(json.dumps(find(sys.argv[2] or None)))")
        done = subprocess.run([sys.executable, "-I", "-c", probe, str(code.parent), str(root or "")], capture_output=True,
                              text=True, env=env, timeout=60, creationflags=NO_WINDOW)
        _require(done.returncode == 0, "media-review.earshot-home", done.stderr[-400:])
        return json.loads(done.stdout)

    _require(look() is None, "media-review.earshot-home", "an empty workspace still reported an Earshot install")
    (install / "venv" / scripts).parent.mkdir(parents=True)
    (install / "venv" / scripts).write_bytes(b"")
    old = look()
    _require(old and old["version"] == "0.2" and old["fallback"] and "older 0.2" in (old["note"] or ""), "media-review.earshot-home",
             f"the old venv alone was not used as a said fallback: {old}")
    (install / "venv-1.0" / scripts).parent.mkdir(parents=True)
    (install / "venv-1.0" / scripts).write_bytes(b"")
    new = look()
    _require(new and new["version"] == "1.0" and not new["fallback"] and Path(new["home"]).resolve() == install.resolve(),
             "media-review.earshot-home", f"venv-1.0 beside the release was not preferred: {new}")
    other = Path(folder) / "elsewhere"
    ((other / ".agent_control/earshot/venv-1.0") / scripts).parent.mkdir(parents=True, exist_ok=True)
    ((other / ".agent_control/earshot/venv-1.0") / scripts).write_bytes(b"")
    hinted = look(other)
    _require(hinted and Path(hinted["home"]).resolve() == (other / ".agent_control/earshot").resolve(), "media-review.earshot-home",
             f"the service root (--root) was not looked in first: {hinted}")
    return {"releaseFinds": new["version"], "fallbackNote": old["note"], "serviceRootFirst": True}


def earshot_make_check(folder):
    """Make, build and list with the real Earshot 1.0; the soundcraft manual's checks pass on the results, fail on misses."""
    from . import earshot_home, earshot_sounds
    from .manual_check_proof import require
    from .sfx_review import check
    install = earshot_home.find()
    _require(install is not None and install["version"] == "1.0", "media-review.earshot-make",
             "Earshot 1.0 is not installed for this checkout: " + ((install or {}).get("note") or earshot_home.missing_text()))
    folder = Path(folder)
    folder.mkdir(parents=True, exist_ok=True)
    made = earshot_sounds.make(None, folder, {"want": "a soft click for a button", "out": "click.wav", "use": "interface"})
    _require(Path(made["path"]).is_file() and made["listened"] and made["sound"], "media-review.earshot-make", f"make wrote nothing heard: {made}")
    built = earshot_sounds.build(None, folder, {"want": "rain on a tin roof", "out": "rain.wav"})
    _require(Path(built["path"]).is_file() and built["recipePath"] and Path(built["recipePath"]).is_file() and built["listened"],
             "media-review.earshot-make", f"build wrote no sound or no recipe: {built}")
    proven = []
    for name, result in (("make-sound", made), ("build-sound", built)):
        heard = check(result["path"], use="interface")
        proven.append(require("soundcraft", "overview", "ears-made-listened", heard, results={"made": result}, tool="neyvia.ears.check",
                              args={"files": result["path"]}, misses=[{**heard, "listened": False}]))
    found = earshot_sounds.designs(None, {"search": "button click", "limit": 5})
    _require(found["count"] >= 1 and found["designs"][0]["id"], "media-review.earshot-make", f"no design found for a button click: {found}")
    proven.append(require("soundcraft", "overview", "ears-designs-found", found, inputs={"search": "button click"}, tool="neyvia.ears.designs",
                          args={"search": "button click"}, misses=[{**found, "count": 0}]))
    book = earshot_sounds.recipes(None, {})
    proven.append(require("soundcraft", "overview", "ears-recipes-listed", book, tool="neyvia.ears.recipes", args={},
                          misses=[{**book, "count": 0}]))
    return {"made": made["sound"], "built": built["sound"], "designs": found["count"], "recipes": book["count"],
            "checks": [row["check"] for row in proven], "makeSeconds": made["seconds"], "buildSeconds": built["seconds"]}


if __name__ == "__main__":
    import sys
    import tempfile
    with tempfile.TemporaryDirectory() as folder:
        print(json.dumps(self_check(Path(sys.argv[1]) if len(sys.argv) > 1 else Path(folder)), indent=1))
