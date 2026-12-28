"""Timestamped film observations. Pixel measurements use every presentation frame.

Text is local OCR on changed imagery. Absence of an OCR line is not evidence that
the film contains no writing. Timeline keys are stable across insertions elsewhere.
"""

import json
import math
import subprocess
from .audio_timeline import observe_track
import time

import numpy as np
from PIL import Image


def _bounds(words):
    x = min(word[1] for word in words)
    y = min(word[2] for word in words)
    right = max(word[1] + word[3] for word in words)
    bottom = max(word[2] + word[4] for word in words)
    return x, y, right, bottom


def _boxes_overlap(a, b):
    x, y, w, h = a
    X, Y, W, H = b
    area = max(0, min(x + w, X + W) - max(x, X)) * max(0, min(y + h, Y + H) - max(y, Y))
    return area > 0.25 * min(w * h, W * H)


def _same_ink(template, region):
    """The same glyphs in a box: near-identical pixels, or the same ink shape while a glow or colour settles."""
    if np.mean(np.abs(template - region)) < 6:
        return True
    if int(region.max()) - int(region.min()) < 40:
        return False
    a = template > (int(template.min()) + int(template.max())) / 2
    b = region > (int(region.min()) + int(region.max())) / 2
    return (a & b).sum() >= 0.8 * max(1, (a | b).sum())


def _large_type(image, lines, recognize, scale=3, tall=54):
    """Windows OCR returns nothing for glyphs taller than about 100 px (a one-word spectacle card).

    Ink taller than `tall` px that no line read explains is read again at 1/`scale` size; only lines that come back
    at least `tall` px high and overlap no line already read are added, in full-size coordinates.
    """
    g = np.asarray(image)[..., 1].astype(np.int16)
    ink = np.abs(g - int(np.median(g))) > 60
    rects = []
    for _, words in lines:
        if words:
            x, y, r, b = _bounds(words)
            rects.append((x, y, r, b))
            ink[max(0, int(y) - 4) : int(b) + 4, max(0, int(x) - 4) : int(r) + 4] = False
    rows = ink.any(axis=1)
    run = best = 0
    for filled in rows:
        run = run + 1 if filled else 0
        best = max(best, run)
    if best < tall:
        return []
    small = image.resize((max(1, image.width // scale), max(1, image.height // scale)), Image.Resampling.LANCZOS)
    found = []
    for text, words in recognize(small):
        if not words or not text.strip():
            continue
        words = [(w[0], w[1] * scale, w[2] * scale, w[3] * scale, w[4] * scale) for w in words]
        x, y, r, b = _bounds(words)
        if b - y < tall:
            continue
        overlap = any(
            max(0, min(r, R) - max(x, X)) * max(0, min(b, B) - max(y, Y)) > 0.3 * min((r - x) * (b - y), (R - X) * (B - Y))
            for X, Y, R, B in rects
        )
        if not overlap:
            found.append((text, words))
    return found


def read_text_window(clip, state):
    """Reuse unchanged bands across OCR samples; overlap bands to keep whole lines.

    OCR runs on samples (cuts and every 0.4 s), so a line is first read up to a sample late. A new line's start is
    moved back over the recent frames whose pixels in its box already match it (the same test that ends a line).
    """
    from collections import deque
    from .laya_glance_image import _recognize

    if state.get("unavailable"):
        return
    recent = state.setdefault("recent", deque(maxlen=48))
    for index, (frame, at) in enumerate(zip(clip["frames"], clip["times"])):
        height, width = frame.shape[:2]
        thumb = frame[::3, ::3, 1]
        recent.append((float(at), thumb))
        previous = state["active"]
        stable = []
        for track in previous:
            region = thumb[track["slice"]]
            if np.mean(np.abs(track["template"] - region)) < 6:
                stable.append(track)
            elif "departure" not in track:
                track["departure"] = float(at)
        if index not in clip["ocrFrames"]:
            continue
        active = list(stable)
        for band in range(3):
            y0, y1 = height * band // 3, height * (band + 1) // 3
            top = max(0, y0 - min(72, height // 5))
            part = frame[top : min(height, y1 + min(72, height // 5))]
            sample = part[::4, ::4, 1].astype(np.int16)
            last, lines = state["bands"].get(band, (None, []))
            if last is None or np.count_nonzero(np.abs(last - sample) > 16) > 3:
                try:
                    # Previously read lines whose pixels still match need no new OCR.
                    image = Image.fromarray(part).convert("RGBA")
                    for track in stable:
                        left, upper, right, lower = track["rect"]
                        if lower > top and upper < top + len(part):
                            image.paste(
                                "black", (left, max(0, upper - top), right, min(len(part), lower - top))
                            )
                    lines = _recognize(image)
                    lines = lines + _large_type(image, lines, _recognize)
                except (ImportError, RuntimeError, OSError, subprocess.TimeoutExpired) as exc:
                    for track in previous:
                        track["end"] = track.pop("departure", float(at))
                    state["active"] = []
                    state["unavailable"] = "OCR ended at %.3fs: %s" % (at, exc)
                    return
                state["bands"][band] = sample, lines
            for text, words in lines:
                if not words or not text.strip():
                    continue
                x, y, right, bottom = _bounds(words)
                y, bottom = y + top, bottom + top
                if not y0 <= (y + bottom) / 2 < y1:
                    continue
                edges = [
                    edge
                    for edge, touches in (
                        ("left", x <= 1),
                        ("right", right >= width - 1),
                        ("top", y <= 1),
                        ("bottom", bottom >= height - 1),
                    )
                    if touches
                ]
                rect = (
                    max(0, math.floor(x)),
                    max(0, math.floor(y)),
                    min(width, math.ceil(right)),
                    min(height, math.ceil(bottom)),
                )
                left, upper, r, b = rect
                region = (slice(upper // 3, (b + 2) // 3), slice(left // 3, (r + 2) // 3))
                if not thumb[region].size:
                    continue
                sx, sy = state["size"][0] / width, state["size"][1] / height
                box = tuple(round(v) for v in (x * sx, y * sy, (right - x) * sx, (bottom - y) * sy))
                cut = ",".join(edges) or "none"
                track = next(
                    (
                        t
                        for t in previous
                        if t["text"] == text
                        and t["cut"] == cut
                        and abs(t["box"][0] - box[0]) < max(12, box[3])
                        and abs(t["box"][1] - box[1]) < max(6, box[3] / 2)
                    ),
                    None,
                )
                fresh = track is None
                if fresh:
                    track = dict(start=float(at), text=text, box=box, cut=cut)
                    state["tracks"].append(track)
                if not any(t is track for t in active):
                    active.append(track)
                track.update(rect=rect, slice=region, template=thumb[region].astype(np.int16))
                if fresh:
                    # Never back into the time of an earlier line in the same box (a typing build, a counter).
                    floor = max((t.get("end", t.get("departure", -1.0)) for t in state["tracks"]
                                 if t is not track and _boxes_overlap(t["box"], box)), default=-1.0)
                    for seen, old in reversed(list(recent)[:-1]):
                        if (seen < floor or old.shape != thumb.shape
                                or not _same_ink(track["template"], old[region].astype(np.int16))):
                            break
                        track["start"] = seen
        identities = {id(t) for t in active}
        for track in previous:
            if id(track) not in identities:
                track["end"] = track.pop("departure", float(at))
                del track["template"]
            else:
                track.pop("departure", None)
        state["active"] = active


def _shift(a, b):
    """Translation on one textured patch by phase correlation."""
    if a.std() < 5 or b.std() < 5:
        return (0, 0)
    cross = np.fft.rfft2(b - b.mean()) * np.fft.rfft2(a - a.mean()).conj()
    corr = np.fft.irfft2(cross / np.maximum(np.abs(cross), 1e-8), s=a.shape)
    y, x = np.unravel_index(corr.argmax(), corr.shape)
    if corr[y, x] < 0.15:
        return (0, 0)
    return (
        int(x if x <= a.shape[1] // 2 else x - a.shape[1]),
        int(y if y <= a.shape[0] // 2 else y - a.shape[0]),
    )


def collector():
    events = []

    def add(kind, at, end=None, detail=""):
        span = f"{at:.3f}" if end is None else f"{at:.3f}-{end:.3f}"
        events.append((at, kind, (kind + " " + span + " " + detail).rstrip()))

    return events, add


def keyed(events):
    timeline = {}
    for at, kind, line in sorted(events):
        base = f"{at:013.6f}-{kind}"
        key = base
        suffix = 1
        while key in timeline:
            suffix += 1
            key = f"{base}-{suffix}"
        timeline[key] = line
    return timeline


def observe_audio(path, seconds=180, *, reference_dir=None):
    events, add = collector()
    before = path.stat()
    from . import ears
    deadline = time.monotonic() + seconds
    sketch = [] if reference_dir is not None else None
    coverage = observe_track(path, deadline, add, ears=True, sketch=sketch)
    hits = sorted(t for t,kind,_ in events if kind == "accent")
    events[:] = [row for row in events if row[1] != "accent"]
    stamps, joins = ears.picture_joins(path, deadline) if coverage["picture"] else ([], [])
    ears.align(stamps, joins, hits, add)
    coverage["sha256"] = ears.digest(path)
    after = path.stat()
    if (before.st_mtime_ns, before.st_size) != (after.st_mtime_ns, after.st_size):
        raise ValueError("Audio changed during observation; observe the saved edit again")
    if sketch and coverage["duration"] <= 3600:
        eligible = np.zeros(len(sketch), dtype=bool)
        phrases = []
        for _,kind,line in events:
            if kind in {"music","speech"}:
                start,end = ears.span(line)
                a = max(0,round((start-coverage["start"])*10))
                b = min(len(sketch),round((end-coverage["start"])*10))
                if kind == "music":
                    eligible[a:b] = True
                else:
                    phrases.append((start,end))
        for start,end in phrases:
            a = max(0,int((start-coverage["start"])*10)-2)
            b = min(len(sketch),int(np.ceil((end-coverage["start"])*10))+2)
            eligible[a:b] = False
        inferred = []
        matched = ears.reference_mix(reference_dir,path,coverage["sha256"],sketch,eligible,
                                     phrases,coverage,lambda *row: inferred.append(row))
        if matched:
            # Prefer the observed prior backing inside the matching utterance only.
            events[:] = [row for row in events if row[1] not in {"mask","duck"}
                         or not any(a-.5 <= row[0] <= b+.5 for a,b in matched)]
            for row in inferred:
                add(*row)
    lines = keyed(events)
    findings = ears.judge(lines)
    for key, finding in findings.items():
        lines[key] += " fix=" + finding["fix"]["action"]
    lines = {key: line+" ref="+key for key,line in lines.items()}
    return {"coverage": coverage, "timeline": lines, "findings": findings}


def observe_film(path, seconds=180, *, review_frames=None):
    from concurrent.futures import ThreadPoolExecutor

    deadline = time.monotonic() + seconds
    stat = path.stat()
    sound_events, add_sound = collector()
    with ThreadPoolExecutor(max_workers=1) as pool:
        sound = pool.submit(observe_track, path, deadline, add_sound, film=True)
        events, coverage = _visual_events(path, seconds, review_frames)
        coverage["audio"] = sound.result()
    events += sound_events
    if review_frames is not None:
        derived, add = collector()
        review_frames.extend_timeline(path, events, add, coverage["duration"], coverage["audio"], deadline)
        events += derived
    after = path.stat()
    if (stat.st_size, stat.st_mtime_ns) != (after.st_size, after.st_mtime_ns):
        raise ValueError("Film changed during observation; observe the saved edit again")
    return {"timeline": keyed(events), "coverage": coverage}


def _visual_events(path, seconds, review_frames=None):
    from .perception_video import stream, observed_text_tracks

    deadline = time.monotonic() + seconds
    events, add = collector()
    status = {}
    text = {"tracks": [], "active": [], "bands": {}}
    stamps, means, changes, colors, moves, blacks = [], [], [], [], [], []
    previous = older = anchor = motion_ref = None
    hold = 0
    last_bucket = -1
    last_motion = -10
    for window in stream(path, status=status, seconds=seconds, max_width=1280, window_bytes=24_000_000):
        text["size"] = status["width"], status["height"]
        chosen = []
        for j, (rgb, stamp) in enumerate(zip(window["frames"], window["times"])):
            at = float(stamp)
            i = len(stamps)
            image = Image.fromarray(rgb).resize((160, 90), Image.Resampling.BOX)
            gray = np.asarray(image.convert("L"), dtype=np.int16)
            delta = float(np.abs(gray - previous).mean()) if previous is not None else 0
            mean = float(gray.mean())
            black = gray.max() < 12
            if review_frames is not None:
                review_frames.append(at, gray)
            if (
                previous is not None
                and older is not None
                and changes[-1] > 12
                and delta > 12
                and np.abs(gray - older).mean() < 2
            ):
                if not blacks[-1]:
                    add("flash" if means[-1] - mean > 45 else "pop", stamps[-1])
            if anchor is None or black or np.abs(anchor - gray).mean() >= 0.16:
                if anchor is not None and i - hold >= 3 and at - stamps[hold] >= 0.30:
                    add("hold", stamps[hold], at, f"still frames={i-hold}")
                hold, anchor = i, None if black else gray
            bucket = int((at + 0.00001) / 0.4)
            if bucket != last_bucket or delta > 9:
                chosen.append(j)
                last_bucket = bucket
            motion = ""
            if at - last_motion >= 0.30 and motion_ref is not None:
                lx, ly = _shift(motion_ref[:, :80], gray[:, :80])
                rx, ry = _shift(motion_ref[:, 80:], gray[:, 80:])
                if lx * rx < 0 and abs(ry - ly) < 3:
                    motion = "push"
                elif abs(lx - rx) + abs(ly - ry) <= 2 and abs(lx) + abs(ly) >= 2:
                    motion = "pan"
            if at - last_motion >= 0.30:
                last_motion, motion_ref = at, gray
            codes = (np.asarray(image)[::3, ::3] // 32).astype(np.int16)
            mode = int(
                np.bincount(
                    (64 * codes[:, :, 0] + 8 * codes[:, :, 1] + codes[:, :, 2]).ravel(), minlength=512
                ).argmax()
            )
            stamps.append(at)
            means.append(mean)
            changes.append(delta)
            blacks.append(bool(black))
            colors.append(mode)
            moves.append(motion)
            older, previous = previous, gray
        observed_text_tracks(dict(window, ocrFrames=set(chosen)), text, timeline=True)
        if time.monotonic() >= deadline:
            raise TimeoutError("Film timeline exceeded its wall-time limit")
    if not status["complete"]:
        raise RuntimeError(status["unobserved"] or "Incomplete film decode")
    n = len(stamps)
    end = status.get("videoDuration", status.get("duration")) or stamps[-1] + (
        stamps[-1] - stamps[-2] if n > 1 else 0.04
    )
    stamps.append(end)
    if anchor is not None and n - hold >= 3 and end - stamps[hold] >= 0.30:
        add("hold", stamps[hold], end, f"still frames={n-hold}")
    start = None
    for i, black in enumerate(blacks + [False]):
        if black and start is None:
            start = i
        if not black and start is not None:
            add("black", stamps[start], stamps[i], f"frames={i-start}")
            start = None
    from .ears import cuts as cut_indices
    cuts = [0, *cut_indices(changes, blacks)]
    for a, b in zip(cuts, cuts[1:] + [n]):
        code = int(np.bincount(colors[a:b]).argmax())
        color = "#%02x%02x%02x" % tuple(32 * c + 16 for c in (code // 64, code // 8 % 8, code % 8))
        delta = np.mean(changes[a + 1 : b]) if b - a > 1 else 0
        movement = [m for m in moves[a:b] if m]
        motion = (
            "still"
            if delta < 0.16
            else max(("pan", "push"), key=movement.count) if movement else "fast" if delta > 6 else "drift"
        )
        add("shot", stamps[a], stamps[b], f"motion={motion} mean={np.mean(means[a:b]):.1f} dominant={color}")
        if a:
            luma = np.diff(means[max(0, a - 5) : min(n, a + 6)])
            kind = (
                "black"
                if blacks[a] or blacks[a - 1]
                else (
                    "fade"
                    if len(luma) > 4 and (np.all(luma > 1) or np.all(luma < -1))
                    else "move" if moves[a] else "cut"
                )
            )
            carried = [t["text"] for t in text["tracks"] if t["start"] < stamps[a] < t.get("end", end)]
            add("join", stamps[a], detail=f"kind={kind} carried={json.dumps(carried, ensure_ascii=False)}")
    opened = []
    for track in text["tracks"]:
        a, b = track["start"], track.get("end", end)
        x, y, w, h = track["box"]
        words = json.dumps(track["text"], ensure_ascii=False)
        add(
            "text",
            a,
            b,
            f"{words} at={x},{y},{w},{h} px={h} cut={track['cut']} read={b-a:.2f}/{len(track['text'].split())/3+.5:.2f}s",
        )
        opened = [t for t in opened if t.get("end", end) > a]
        for other in opened:
            ox, oy, ow, oh = other["box"]
            area = max(0, min(x + w, ox + ow) - max(x, ox)) * max(0, min(y + h, oy + oh) - max(y, oy))
            if area > 0.25 * min(w * h, ow * oh):
                add("overlap", a, detail=f"{words} over {json.dumps(other['text'], ensure_ascii=False)}")
        opened.append(track)
    return events, {
        "frames": n,
        "duration": end,
        "size": list(text["size"]),
        "text": text.get("unavailable") or "local OCR on changed bands; sampled at cuts and every 0.4s, large type read again at 1/3 size; a line starts at the first frame whose pixels match it",
        "motion": "160x90 measurements on every presentation frame; shot and motion labels are estimates",
    }


def render(observation):
    coverage = observation["coverage"]
    rows = [
        f"S {observation.get('layer', 'video')} [untrusted timeline]"
        + (f" frames={coverage['frames']}" if "frames" in coverage else "")
        + " duration="
        + str(coverage["duration"]),
        "E coverage " + json.dumps(coverage, ensure_ascii=False),
    ]
    if observation.get("layer") == "audio" and observation.get("handle"):
        rows.append("S audio observationHandle=" + observation["handle"])
    if observation.get("mode") == "diff":
        rows.extend("D " + json.dumps(op, ensure_ascii=False) for op in observation["diff"])
    else:
        # observe_film keys events by time; the perception layer already lists them.
        timeline = observation["timeline"]
        rows.extend("E " + line for line in (timeline.values() if isinstance(timeline, dict) else timeline))
    return "\n".join(rows) + "\n"
