"""Local review of time-keyed film evidence. Re-review changed event keys only."""
from contextlib import contextmanager

import bisect
import hashlib
import json
import os
import re
import subprocess
import tempfile
import time
from pathlib import Path

import numpy as np

from . import manual_state, video_timeline
from .durability import atomic_write_json
from .resource_admission import host_lock
from .proof_contracts import ContractViolation


class FrameWindows:
    """Seek selected presentation frames in the timeline decoder's scratch thumbnails."""

    def __init__(self, stream):
        self.stream = stream
        self.times = []
        self.empty = []

    def append(self, at, gray):
        self.times.append(at)
        self.stream.write(gray.astype(np.uint8).tobytes())
        # Dark canvases with a few bright pixels can evade Track A's black detector.
        self.empty.append(gray.mean() < 32 and np.count_nonzero(gray > 48) < gray.size * .003)

    def project(self, at):
        # Timeline times are rounded to the closest millisecond.
        index = max(0, bisect.bisect_right(self.times, at + .0005) - 1)
        self.stream.seek(index * 160 * 90)
        gray = np.frombuffer(self.stream.read(160 * 90), np.uint8).reshape(90, 160)
        active = np.nonzero(gray > 48)
        box = None
        if active[0].size:
            y, x = active
            box = [int(x.min()), int(y.min()), int(x.max()), int(y.max())]
        return dict(frame=index, at=round(self.times[index], 3), size=[160, 90],
                    meanLuma=round(float(gray.mean()), 2), brightPixels=int(active[0].size),
                    brightBounds=box)

    def extend_timeline(self, path, events, add, end, audio, deadline):
        black_runs = {span(line)[:2] for _, kind, line in events if kind == "black"}
        begin = None
        for i, empty in enumerate(self.empty + [False]):
            if empty and begin is None:
                begin = i
            elif not empty and begin is not None:
                if (begin and i < len(self.times) and
                        (round(self.times[begin], 3), round(self.times[i], 3)) not in black_runs):
                    add("empty", self.times[begin], self.times[i], "near-empty interior interval")
                begin = None

        # Derived rows have stable keys too. A changed dependency invalidates the
        # corresponding finding even when its own time falls outside the edit.
        beats = sorted(at for at, kind, _ in events if kind == "beat")
        for i, (at, kind, line) in enumerate(events):
            if kind == "join" and line.endswith("kind=cut carried=[]"):
                j = bisect.bisect_left(beats, at)
                if any(abs(t - at) <= .1 for t in beats[max(0, j-1):j+1]):
                    events[i] = at, kind, line + " estimatedBeatWithin=0.1s"
        first_text = next((span(line) for _, kind, line in sorted(events) if kind == "text"), None)
        sound = sorted((at, line) for at, kind, line in events if kind == "sound")
        silent = [span(line)[:2] for _, kind, line in events if kind == "silence"]
        if audio == "no audio stream":
            add("missing-audio", 0, end, audio)
            silent.append((0, end))
        elif sound and sound[0][0] > 0:
            silent.append((0, sound[0][0]))
        if first_text and first_text[0] < 3:
            at = first_text[0]
            for a, b in silent:
                if a <= at + .1 and b - at >= .3:
                    add("silent-opening", at, b, "opening type under the timeline silence threshold")
                    break

        prior = None
        for at, line in sound:
            a, b, _, _ = span(line)
            if b - a < .4:  # BS.1770 needs a full 400 ms block.
                continue
            level = float(re.search(r"lufs=([-\d.]+)", line)[1])
            if prior is not None and abs(level - prior) >= 6:
                kind = "hit" if level > prior else "drop"
                add(kind, at, detail=f"{prior:.1f} to {level:.1f} LUFS in adjacent windows")
            prior = level
        if sound and end >= 3:
            from .laya_video import tools
            proc = subprocess.run([tools()["ffmpeg"], "-nostdin", "-hide_banner", "-nostats",
                "-protocol_whitelist", "file,pipe", "-i", str(path), "-map", "0:a:0", "-af",
                "ebur128=framelog=verbose", "-f", "null", "-"], capture_output=True,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0), check=True,
                timeout=max(.01, deadline - time.monotonic()))
            matches = re.findall(rb"LRA:\s+([\d.]+) LU\b", proc.stderr)
            if not matches:
                raise ValueError("FFmpeg did not report loudness range")
            add("range", 0, end, f"LRA={float(matches[-1]):.1f} LU")


def span(line):
    kind, raw, *tail = line.split(" ", 2)
    match = re.fullmatch(r"(-?\d+\.\d+)(?:-(-?\d+\.\d+))?", raw)
    return float(match[1]), float(match[2] or match[1]), kind, tail[0] if tail else ""


def text_context(rows, height=1080):
    """Which text rows are statements a viewer reads, and from when.

    A typewriter or word-by-word build shows up as rows whose words begin a later, longer row in the same band;
    the reader follows the build, so the final line is judged from the build's first frame and the partial rows
    are not judged at all. Text under 2.2 % of the frame height is interface detail, not a statement. A reading
    seen in a single OCR sample (under 0.1 s) has an unknown true duration, so it is not judged for reading time.
    Returns {key: start} for statements to judge; rows absent from it skip the reading-time rule only.
    """
    parsed = []
    for key, line in rows.items():
        if not line.startswith("text "):
            continue
        a, b, _, detail = span(line)
        words, offset = json.JSONDecoder().raw_decode(detail)
        box = re.search(r" at=(\d+),(\d+),(\d+),(\d+)", detail[offset:])
        px = re.search(r" px=(\d+)", detail[offset:])
        y = int(box[2]) + int(box[4]) / 2 if box else 0
        parsed.append((a, b, key, words.strip(), y, int(px[1]) if px else 0))
    parsed.sort()
    from difflib import SequenceMatcher

    def same_line(w1, w2):
        short, long_ = sorted((w1.lower(), w2.lower()), key=len)
        if not short:
            return False
        # a build (fuzzy prefix, OCR may misread a letter) or the same line read again with OCR variation
        return (SequenceMatcher(None, short, long_[:len(short)]).ratio() >= .8 and len(short) >= 4
                or SequenceMatcher(None, w1.lower(), w2.lower()).ratio() >= .75)

    # One reading track per line: rows that continue within 0.8 s, read alike and stay near the same place
    # (lines in a zooming or sliding interface move and grow) are one statement seen from the first row.
    groups = []
    for row in parsed:
        a, b, key, words, y, px = row
        for g in reversed(groups):
            if a - g["end"] > .8:
                continue
            if abs(y - g["y"]) <= .15 * height and same_line(words, g["words"]):
                g.update(end=max(g["end"], b), y=y, px=max(g["px"], px), rows=g["rows"] + [row])
                if len(words) >= len(g["words"]):
                    g["words"] = words
                break
        else:
            groups.append(dict(start=a, end=b, y=y, px=px, words=words, rows=[row]))
    small = .022 * height
    judged = {}
    for g in groups:
        last = max(g["rows"], key=lambda r: (r[1], len(r[3])))
        if g["px"] >= small and g["end"] - g["start"] >= .1:
            judged[last[2]] = (g["start"], g["end"], g["words"])
    return judged


def judge_row(line, statement=None):
    """statement: None judges the row alone; False skips reading time; (start, end, words) from text_context."""
    a, b, kind, detail = span(line)
    found = []

    def note(rule, evidence, fix, image=False, begin=None, until=None):
        found.append(dict(rule=rule, start=a if begin is None else begin, end=b if until is None else until,
                          evidence=evidence, fix=fix, image=image))

    if kind == "text":
        words, offset = json.JSONDecoder().raw_decode(detail)
        edges = re.search(r" cut=(\S+)", detail[offset:])[1]
        begin, until, line_words = (statement if isinstance(statement, tuple) else (a, b, words))
        needed = len(line_words.split()) / 3 + .5
        if statement is not False and until - begin + .001 < needed:
            seen = f" (one line read from {begin:.2f}s)" if (begin, until) != (a, b) else ""
            note("reading-time", f"{line_words!r} visible {until-begin:.2f}s{seen}, needs {needed:.2f}s",
                 f"Hold this line for {needed:.2f}s or shorten the copy.", begin=begin, until=until)
        if edges != "none":
            note("cut-text", f"{words!r} touches {edges}", "Move the entire line inside the frame.", True)
    elif kind == "join":
        if detail == "kind=cut carried=[]":
            note("check-carry", "Hard cut with no tracked text crossing it.",
                 "Check the visual or audio connection. Carry a subject or sound across if it is missing.", True)
    elif kind == "range":
        if float(detail.split("=")[1].split()[0]) <= 3:
            note("flat-range", detail, "Lower the bed before a reveal and bring the accent forward.")
    elif kind in RULES:
        rule, fix, image = RULES[kind]
        note(rule, detail or kind, fix, image)
    return found


RULES = {
    "black": ("black", "Trim the black interval or extend the adjacent shot.", True),
    "empty": ("near-empty", "Bring the next visible element in before the outgoing one disappears.", True),
    "hold": ("frozen-hold", "Check whether the hold is intended. Trim it or restore motion.", True),
    "overlap": ("text-overlap", "Separate the lines spatially or finish the first exit before the second enters.", True),
    "silence": ("silence", "Check the pause against the picture and extend the bed if unintended.", False),
    "zero": ("digital-silence", "Digital zero reads as a broken track; put room tone or a held note under it if the quiet is meant.", False),
    "silent-opening": ("silent-opening", "Bring the first cue in with the opening type.", False),
    "missing-audio": ("missing-audio", "Include the intended sound track in the export.", False),
    "hit": ("level-hit", "Check the accent against the picture and soften it if unintended.", False),
    "drop": ("level-drop", "Check the level change and ride the gain if unintended.", False),
    "pop": ("frame-pop", "Remove the isolated frame or match its neighbours.", True),
    "flash": ("flash", "Match the frame exposure to adjacent frames.", True),
}


def _still(path, at, out, width):
    from .laya_video import tools
    subprocess.run([tools()["ffmpeg"], "-nostdin", "-v", "error", "-ss", f"{max(0.0, at):.3f}", "-i", str(path),
                    "-frames:v", "1", "-vf", f"scale={width}:-2", "-q:v", "4", "-y", str(out)],
                   check=True, capture_output=True, timeout=60, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    return out


def _stills(path, wanted, folder, width):
    """wanted: {name: seconds}. One fast seek per still, four at a time."""
    from concurrent.futures import ThreadPoolExecutor
    folder.mkdir(parents=True, exist_ok=True)
    with ThreadPoolExecutor(4) as pool:
        jobs = {name: pool.submit(_still, path, at, folder / f"{name}.jpg", width) for name, at in wanted.items()}
    return {name: job.result() for name, job in jobs.items()}


def _sheets(stills, times, folder, per=24, columns=6, cell=(320, 180)):
    """Contact sheets of shot frames, each cell stamped with its time, so one look covers many shots."""
    from PIL import Image, ImageDraw
    sheets = []
    for s0 in range(0, len(times), per):
        chunk = times[s0:s0 + per]
        rows = -(-len(chunk) // columns)
        sheet = Image.new("RGB", (columns * cell[0], rows * (cell[1] + 22)), "#111")
        draw = ImageDraw.Draw(sheet)
        for j, at in enumerate(chunk):
            x, y = j % columns * cell[0], j // columns * (cell[1] + 22)
            with Image.open(stills[f"shot-{s0 + j:03d}"]) as im:
                sheet.paste(im.convert("RGB").resize(cell), (x, y + 22))
            draw.text((x + 6, y + 4), f"{at:.2f}s", fill="#fff")
        out = folder / f"sheet-{len(sheets) + 1}.jpg"
        sheet.save(out, quality=85)
        sheets.append(dict(image=str(out), first=round(chunk[0], 2), last=round(chunk[-1], 2), cells=len(chunk)))
    return sheets


FAILURE = re.compile(r"\berror|\bfail|couldn.?t|could not|\bstopped (?:with|by)|needs attention|not reported|\bwarning|"
                     r"\bdenied\b|\bcrash|timed out|\bstill open\b|\bunproven\b|not evidenced|\bblocked\b", re.I)
FINISHED = re.compile(r"(?<!when )(?<!when it is )(?<!when it's )\b(?:done|finished|completed?)\b", re.I)


def _caption(at, statements):
    """(caption, context): the longest statement on screen at `at` (else the last one that left within 3 s), and
    every statement on screen then or in the 3 s before, which together say what the moment claims."""
    covering = [row for row in statements if row[0] - .2 <= at <= row[1] + .2]
    recent = [row for row in statements if row[1] < at and at - row[1] <= 3]
    shown = covering or ([max(recent, key=lambda row: row[1])] if recent else [])
    caption = max(shown, key=lambda row: len(row[2]))[2] if shown else ""
    return caption, [row[2] for row in covering + recent]


def screen_states(stills, times, statements):
    """Read each shot frame at 2x (interface text is ~10 px tall at 1080p; the timeline OCR runs at 1280 px wide) and
    keep state words that contradict the caption over them: a failure state under a caption that names none, or a
    finished state under a caption that says something is blocked or unproven."""
    from PIL import Image
    from .laya_glance_image import _recognize
    found, seen = [], set()
    for i, at in enumerate(times):
        name = f"shot-{i:03d}"
        with Image.open(stills[name]) as im:
            lines = _recognize(im.convert("RGB").resize((im.width * 2, im.height * 2), Image.Resampling.LANCZOS).convert("RGBA"))
        caption, context = _caption(at, statements)
        caption_fails = any(FAILURE.search(words) for words in context)
        said = [" ".join(words.lower().split()) for words in context]
        for text, _ in lines:
            text = " ".join(text.split())
            low = text.lower()
            # A line the film states in large type is the story itself, not a contradiction of it.
            if not text or any(low in words or words in low for words in said if words):
                continue
            if FAILURE.search(text) and not caption_fails:
                kind = "failure state the caption does not mention"
            elif FINISHED.search(text) and caption_fails:
                kind = "finished state under a caption that says it is not"
            else:
                continue
            key = (re.sub(r"\W+", " ", text.lower()).strip()[:60], caption)
            if key in seen:
                continue
            seen.add(key)
            found.append(dict(at=round(at, 2), text=text[:160], caption=caption, kind=kind, image=str(stills[name])))
    return found


def directed_look(path, rows, changed, statements, images, folder, end):
    """What the reviewer should look at, and the questions only looking answers.

    CL readings are estimates: OCR misses or misreads words and LUFS rows lag. The look list makes the reviewer
    open the pictures behind each finding and every shot instead of reasoning from the rows alone.
    """
    shots = sorted(span(rows[k])[:2] for k in changed & rows.keys() if rows[k].startswith("shot "))
    times = []
    for a, b in shots:
        n = max(1, int((b - a) // 2.5))
        times.extend(a + (b - a) * (i + .5) / n for i in range(n))
    look = dict(sheets=[], screen=[])
    if times:
        stills = _stills(path, {f"shot-{i:03d}": at for i, at in enumerate(times)}, folder / "shots", 1920)
        look["sheets"] = _sheets(stills, times, folder)
        try:
            look["screen"] = screen_states(stills, times, sorted(statements.values()))
        except (ImportError, RuntimeError, OSError) as exc:
            look["screenUnavailable"] = f"{type(exc).__name__}: {exc}"[:200]
    if images:
        found = _stills(path, {f"finding-{row['frame']:05d}": at for at, row in images.items()}, folder / "findings", 1280)
        for row in images.values():
            row["image"] = str(found[f"finding-{row['frame']:05d}"])
    said = sorted(statements.values())
    if said:
        # The first two and last three statements: an end card alone rarely carries the closing claim.
        picked = {f"opening-{i}": row for i, row in enumerate(said[:2])}
        picked.update({f"closing-{i}": row for i, row in enumerate(said[-3:])})
        story = _stills(path, {name: (row[0] + row[1]) / 2 for name, row in picked.items()}, folder / "story", 1280)
        side = lambda prefix: [dict(at=round(row[0], 2), words=row[2], image=str(story[name]))
                               for name, row in picked.items() if name.startswith(prefix)]
        look["story"] = dict(
            opening=side("opening"), closing=side("closing"),
            ask=[
                "Open the opening and closing frames: does the ending show the answer to the opening, or only say it?",
                "Open every sheet. For each product capture write what the picture actually shows (app, state, action), "
                "then compare it with the line over it; name every claim no picture proves.",
                "Who or what does the film follow from its first seconds, and is it still the subject at the end?",
                "Open the frame of each finding before keeping it; OCR can miss or misread words and LUFS rows lag up to 3 s.",
                "Read the small interface text in each capture (badges, headers, status lines): does any of it say "
                "something the line over it does not? Screen-state lines list the ones found by reading every shot at 2x.",
            ])
    return look


def checked(result, changed, windows):
    """Runtime CL contract for the delta boundary, evidence and suggested edits."""
    opened = {row["frame"] for row in result["frames"]}
    referenced = {f["frame"] for f in result["findings"] if "frame" in f}
    if opened != referenced or any(i < 0 or i >= len(windows.times) for i in opened):
        raise ContractViolation("video.review.changed-evidence: Review opened a frame outside its finding evidence")
    if any(f["key"] not in changed or f["end"] < f["start"] or not f["fix"] for f in result["findings"]):
        raise ContractViolation("video.review.changed-evidence: Review emitted a finding without changed, timed evidence and a fix")


@contextmanager
def review(root, path, output, reset=False, *, motion=False):
    key = hashlib.sha256(os.path.normcase(str(path)).encode()).hexdigest()
    folder = Path(root) / ".neyvia/video-review" / key
    baseline = folder / ("motion-timeline.json" if motion else "timeline.json")
    started = time.monotonic()
    with host_lock(folder / "review.guard"), tempfile.TemporaryFile(dir=folder) as stream:
        initial = path.stat()
        old = json.loads(baseline.read_bytes()) if baseline.exists() and not reset else None
        windows = FrameWindows(stream)
        film = video_timeline.observe_film(path, review_frames=windows)
        rows = film["timeline"]
        authored = {}
        if motion:
            from .video_tools import _sha256
            companion = path.with_suffix(".motion-export.json")
            if companion.resolve().parent != path.parent.resolve():
                raise ValueError("Motion export score must be beside the film")
            score = json.loads(companion.read_bytes())
            if score.get("schema") != "neyvia.motion-export.v1" or _sha256(path) != score["sha256"]:
                raise ValueError("Motion export score does not match the saved MP4")
            if not 16 <= score["scene"]["width"] <= 4096 or not 1 <= score["scene"]["fps"] <= 120:
                raise ValueError("Invalid geometry or frame rate in motion score")
            for f in score["findings"].values():
                a,b = (n/score["scene"]["fps"] for n in f["frames"])
                key = f'motion:{f["handle"]}:{f["rule"]}:{f["frames"][0]}'
                authored[key] = dict(start=a,end=b,rule=f["rule"],handle=f["handle"],fix=f["fix"],
                                     evidence="Authored score: "+f["evidence"], image=True)
                rows[key] = f'motion {a:.5f}-{b:.5f} '+json.dumps(authored[key],ensure_ascii=False)
        patch = manual_state.changes(old["timeline"], rows, "/timeline") if old else []
        changed = {op["path"].split("/")[-1] for op in patch} if old else set(rows)
        findings, images = [], {}
        statements = text_context(rows, (film["coverage"].get("size") or [0, 1080])[1])
        for k in sorted(changed & rows.keys()):
            candidates = ([authored[k].copy()] if k in authored else
                          judge_row(rows[k], statements.get(k, False) if rows[k].startswith("text ") else None))
            for f in candidates:
                if f.pop("image"):
                    at = f["start"]
                    if at not in images:
                        images[at] = windows.project(at)
                    f["frame"] = images[at]["frame"]
                findings.append(dict(key=k, **f))
        if motion:
            # Authoring review projects only findings and retains every exact item in the export score.
            found = _stills(path, {str(row["frame"]): at for at,row in images.items()},
                            Path(output)/"findings",score["scene"]["width"])
            for row in images.values():
                row["image"] = str(found[str(row["frame"])])
            look = {"motionScore":str(companion)}
        else:
            look = directed_look(path, rows, changed, statements, images, Path(output) / "look", film["coverage"]["duration"])
        withdrawn = sorted(changed & set(old["findingKeys"])) if old else []
        # Replace all prior findings for withdrawn keys before applying these rows.
        result = dict(mode="delta" if old else "full", coverage=film["coverage"],
                      timelineRows=len(rows), reviewedRows=len(changed & rows.keys()),
                      patchOperations=len(patch), withdraw=withdrawn, findings=findings,
                      frames=list(images.values()), soundShape=[s for k, s in rows.items()
                      if k in changed and s.startswith(("range ", "zero "))], look=look,
                      wallSeconds=round(time.monotonic()-started, 3))
        checked(result, changed, windows)
        if patch:
            atomic_write_json(output / "patch.json", patch)
        current = path.stat()
        if (initial.st_size, initial.st_mtime_ns) != (current.st_size, current.st_mtime_ns):
            raise ValueError("Film changed during review")
        keys = set(old["findingKeys"]) - changed if old else set()
        keys.update(f["key"] for f in findings)
        yield result
        atomic_write_json(baseline, dict(timeline=rows, findingKeys=sorted(keys)))


def preview(result):
    """Offer representatives of each rule when OCR generates hundreds of candidates."""
    from collections import Counter
    counts = Counter(f["rule"] for f in result["findings"])
    if len(result["findings"]) <= 48 and len(result["withdraw"]) <= 48:
        return result
    groups = {}
    for f in result["findings"]:
        groups.setdefault(f["rule"], []).append(f)
    # Prefer sustained readable text over one-frame typewriter fragments.
    for group in groups.values():
        group.sort(key=lambda f: -(f["end"] - f["start"]))
    chosen = sorted((f for group in groups.values() for f in group[:4]),
                    key=lambda f: (f["start"], f["key"]))
    frames = {f.get("frame") for f in chosen}
    return {**result, "findings": chosen, "counts": dict(counts),
            "openedFrames": len(result["frames"]),
            "frames": [row for row in result["frames"] if row["frame"] in frames],
            "withdraw": result["withdraw"][:48], "withdrawCount": len(result["withdraw"]),
            "fullReview": str(Path(result["manifestPath"]).with_name("result.json"))}


def render(value):
    """Keep OCR inside quoted strings and show each distinct fix only once."""
    def quote(v):
        return json.dumps(v, ensure_ascii=False, separators=(",", ":"))

    lines = [f'S video.review {value["mode"]} rows={value["reviewedRows"]}/{value["timelineRows"]}'
             f' openedFrames={value.get("openedFrames", len(value["frames"]))} manifest={quote(value["manifestPath"])}',
             "E coverage " + quote(value["coverage"])]
    if "counts" in value:
        lines.append("E findingCounts " + quote(value["counts"]))
        lines.append("E allFindings " + quote(value["fullReview"]))
    lines.extend("D withdraw " + quote(key) for key in value["withdraw"])
    lines.extend("E " + s for s in value["soundShape"])
    lines.extend("E frame " + quote(row) for row in value["frames"])
    look = value.get("look") or {}
    if look.get("motionScore"):
        lines.append("E exact-motion-score " + quote(look["motionScore"]))
    for sheet in look.get("sheets", []):
        lines.append(f'E look sheet {sheet["first"]:.2f}-{sheet["last"]:.2f}s cells={sheet["cells"]} image={quote(sheet["image"])}')
    for row in look.get("screen", []):
        lines.append(f'E screen-state {row["at"]:.2f}s {quote(row["text"])} caption={quote(row["caption"])} '
                     f'kind={quote(row["kind"])} image={quote(row["image"])}')
    if look.get("screenUnavailable"):
        lines.append("U screen-state " + quote(look["screenUnavailable"]))
    story = look.get("story")
    if story:
        for side in ("opening", "closing"):
            for row in story[side]:
                lines.append(f'E story {side} {row["at"]:.2f}s {quote(row["words"])} image={quote(row["image"])}')
        lines.extend("E ask " + quote(q) for q in story["ask"])
    shown = {row["frame"]: row["image"] for row in value["frames"] if row.get("image")}
    fixes = {}
    for f in value["findings"]:
        fix = f["fix"]
        if fix not in fixes:
            fixes[fix] = len(fixes) + 1
            lines.append(f'E fix {fixes[fix]} {quote(fix)}')
        frame = f' frame={f["frame"]}' if "frame" in f else ""
        if f.get("frame") in shown:
            frame += " image=" + quote(shown[f["frame"]])
        lines.append(f'E {f["rule"]} {f["start"]:.3f}-{f["end"]:.3f} {quote(f["evidence"])}'
                     f' key={quote(f["key"])} fix={fixes[fix]}{frame}')
    return "\n".join(lines) + "\n"
