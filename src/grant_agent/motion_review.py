"""Motion review (plan 40 idea 54): record an interaction, see its frame timing, compare two recordings.

A recording drives a page in a hidden headless Chrome (never a window on the person's screen) through a short list
of steps (open, click, type, press, wait, wait for, scroll) and keeps, per step:

- every animation frame the page drew (requestAnimationFrame on the page's own clock) -> frame gaps, frames over
  16.7, 33 and 50 ms, the worst gap;
- long tasks and slow input events (PerformanceObserver), so a stall is named with its length;
- the picture whenever it changed (Chrome's screencast, each frame with its own capture time) -> when the first
  visible change came after the step began, and how often the picture changed after that (the "cadence").

`motion.import` reads a video someone recorded (for example the Claude Code app, which cannot be driven hidden: it
is a single-instance app holding the person's own window) and measures the same visible-change numbers from its
frames. `motion.compare` puts two recordings side by side: one video (ffmpeg hstack, both at their real timing), one
contact sheet and one table of numbers. Every number comes from frames or the page's frame clock, never from the
driver's own clock.

Writes only under <state>/.neyvia/motion-review/<id>/. Reads only loopback pages (this PC's own services).
Off: NEYVIA_MOTION_REVIEW=0.

    python -m grant_agent.motion_review record --url http://127.0.0.1:48419/control --steps steps.json --label send
    python -m grant_agent.motion_review import --path reference.mp4 --label claude-app
    python -m grant_agent.motion_review compare --a <id> --b <id>
"""
from __future__ import annotations

import argparse
import base64
import io
import json
import os
import shutil
import statistics
import subprocess
import sys
import time
import uuid
from pathlib import Path
from urllib.parse import urlsplit

MAX_SECONDS = 600
MAX_FRAMES = 4000
CHANGE_PIXELS = 3   # sampled pixels (of 320 x 200) that must differ for a frame to count as a visible change

STEP = {"type": "object", "properties": {
    "do": {"type": "string", "enum": ["goto", "click", "type", "press", "wait", "waitFor", "scroll", "mark"]},
    "selector": {"type": "string"}, "text": {"type": "string"}, "key": {"type": "string"}, "url": {"type": "string"},
    "ms": {"type": "integer", "minimum": 0, "maximum": MAX_SECONDS * 1000}, "delay": {"type": "integer", "minimum": 0, "maximum": 1000},
    "dy": {"type": "integer"}, "name": {"type": "string"}}, "required": ["do"]}
DEFINITIONS = [
    ("motion.record", "Record an interaction on one of this PC's own pages in a hidden browser: open the address, run the "
     "steps (click, type, press, wait, scroll), and keep every drawn frame's timing, long tasks, slow input and each "
     "changed picture. Returns its id, the frame-timing summary per step, a contact sheet and a video.",
     {"url": {"type": "string", "minLength": 1}, "steps": {"type": "array", "items": STEP, "maxItems": 200},
      "viewport": {"type": "string", "enum": ["desktop", "phone"]}, "label": {"type": "string"},
      "signIn": {"type": "boolean"}, "storage": {"type": "object"}}, ["url"]),
    ("motion.import", "Measure a video someone recorded (for example another app doing the same thing): when the "
     "picture first changed and how often it changed, from its frames. Returns its id and summary.",
     {"path": {"type": "string", "minLength": 1}, "label": {"type": "string"}, "start": {"type": "number", "minimum": 0},
      "seconds": {"type": "number", "minimum": 0}}, ["path"]),
    ("motion.compare", "Put two motion recordings side by side: one video at their real timing, one contact sheet and a "
     "table of the same numbers for both (first visible change, change cadence, frame gaps where known).",
     {"a": {"type": "string", "minLength": 1}, "b": {"type": "string", "minLength": 1}, "label": {"type": "string"}}, ["a", "b"]),
    ("motion.receipt", "Read a motion recording or comparison back by its id.", {"id": {"type": "string", "minLength": 1}}, ["id"]),
]
READ = {"motion.receipt"}


def _gray(frames):
    """Rec. 709 luminance as float32, built in place (no float copy of each channel)."""
    import numpy as np
    out=np.empty(frames.shape[:-1],np.float32);tmp=np.empty(frames.shape[:-1],np.float32)
    np.multiply(frames[...,0],np.float32(.2126),out=out,casting='unsafe')
    np.multiply(frames[...,1],np.float32(.7152),out=tmp,casting='unsafe');out+=tmp
    np.multiply(frames[...,2],np.float32(.0722),out=tmp,casting='unsafe');out+=tmp
    return out


def frame_features(frames, carry=None):
    """Per-frame numbers at delivery resolution (no thumbnail can erase a defect).

    carry: luminance of up to two frames just before this window, so a frame-to-frame change across a window
    boundary is measured like any other. The moving-silhouette centre is taken against this window's own
    temporal median background.
    """
    import numpy as np
    gray=_gray(frames);n=len(gray)
    before=[] if carry is None else list(carry)
    means=gray.mean(axis=(1,2),dtype=np.float64)
    d1=np.full(n,np.nan);d2=np.full(n,np.nan)
    for i in range(n):
        prev=gray[i-1] if i>=1 else (before[-1] if before else None)
        prev2=gray[i-2] if i>=2 else (before[i-2] if len(before)>=2-i else None)
        if prev is not None:d1[i]=float(np.mean(np.abs(gray[i]-prev)))
        if prev2 is not None:
            # mean|a-b| >= |mean a - mean b|: when the means already differ by .15 the frame cannot repeat i-2,
            # so that lower bound stands in for the exact number (the duplicated-frame rule reads it the same way).
            bound=abs(float(means[i])-float(means[i-2] if i>=2 else prev2.mean()))
            d2[i]=bound if bound>=.15 else float(np.mean(np.abs(gray[i]-prev2)))
    # Background for the moving-silhouette centre: the median of up to 15 frames spread over the window.
    background=np.median(gray[np.linspace(0,n-1,min(n,15)).astype(int)],axis=0)
    height,width=gray.shape[1:];xs=np.arange(width,dtype=np.float64);ys=np.arange(height,dtype=np.float64)
    centres=np.full((n,2),np.nan)
    for i,frame in enumerate(gray):
        ink=np.abs(frame-background)>25
        mass=int(ink.sum())
        if mass:centres[i]=(ink.sum(axis=0)@xs/mass,ink.sum(axis=1)@ys/mass)
    return dict(means=means,std=gray.std(axis=(1,2)),d1=d1,d2=d2,centres=centres,tail=gray[-2:].copy())


def judge(features, times, *, width, height, duration=0.0, text_tracks=(), moves=(), on_purpose=(), segments=None,
          unobserved=None, began=None, extra=None):
    """The motion rules, run once over the per-frame numbers of the whole observed clip."""
    import numpy as np
    from .eyes_contract import finding, report
    began=began or time.perf_counter()
    means,std,d1,d2=features['means'],features['std'],features['d1'],features['d2']
    count=len(means);times=np.asarray(times,dtype=float)
    rows=[]
    def add(check,i,value,limit,kind='broken',where='delivered frame'):
        rows.append(finding(check,where,value,limit,kind=kind,medium='video',
                            at=float(times[i]),on_purpose=on_purpose))
    if count<2:
        if count and duration>=.5:
            add('frozen-frames',0,round(float(duration),4),.5,'broken' if moves else 'unusual')
        return report(rows,source='decoded-pixels',complete=False,unknown=['Motion needs at least two delivered frames'])
    delta=d1[1:]
    gaps=np.diff(times);step=float(np.median(gaps))
    moving=lambda t:any(m['start']<=t<=m['end'] for m in moves)
    for i in range(count):
        if means[i]<3 or (std[i]<.8 and (i==0 or delta[i-1]>15)):
            add('blank-frame',i,round(float(means[i]),3),'nonblank frame')
    for i in range(1,count-1):
        same=delta[i-1]<.15
        if same and (i==1 or delta[i-2]>=.15):
            j=i
            while j<len(delta) and delta[j]<.15:j+=1
            run=float(times[min(j,len(times)-1)]-times[i-1])
            if moving(float(times[i])):
                add('frozen-frames',i,round(run,4),'motion during move')
            elif run>=.5:
                add('frozen-frames',i,round(run,4),.5,'unusual')
        if not same and i>=2 and d2[i]<.15 and delta[i-1]>.2:
            add('duplicated-frame',i,'returns to frame two steps earlier','new frame','broken' if moving(float(times[i])) else 'unusual')
        if abs(means[i]-(means[i-1]+means[i+1])/2)>50 and abs(means[i-1]-means[i+1])<15:
            add('flash',i,round(float(abs(means[i]-(means[i-1]+means[i+1])/2)),2),50)
        if delta[i-1]>35 and (i==1 or delta[i-2]<delta[i-1]*.35):
            add('jump-cut',i,round(float(delta[i-1]),2),35,'broken' if moving(float(times[i])) else 'unusual')
    if step>0:
        for i,gap in enumerate(gaps):
            if gap>max(.05,step*1.8):
                add('judder',i+1,round(float(gap),5),round(max(.05,step*1.8),5))
                if moving(float(times[i])) and gap>.12:
                    add('frozen-frames',i,round(float(gap),5),'motion during move')
        # Irregular spatial increments at a regular frame rate: track the dominant
        # changed silhouette relative to a temporal median, rather than brightness.
        speed=np.linalg.norm(np.diff(features['centres'],axis=0),axis=1)
        if segments is not None:
            # Two windows have different median backgrounds: a centre jump across that seam is not motion.
            speed[np.diff(np.asarray(segments))!=0]=np.nan
        valid=speed[np.isfinite(speed)&(speed>.2)]
        acceleration=np.diff(speed)
        turns=np.sum((acceleration[1:]*acceleration[:-1]<0)&(np.abs(acceleration[1:])>2))
        if len(valid)>=8 and turns>=6 and np.quantile(valid,.9)>np.quantile(valid,.25)*3 and np.quantile(valid,.9)>4:
            i=int(np.nanargmax(speed))+1
            add('judder',i,round(float(np.quantile(valid,.9)/max(.1,np.quantile(valid,.25))),3),3)
    import re
    for track in text_tracks:
        words=track.get('wordCount',len(re.findall(r"\w+",track.get('text',''))))
        needed=max(.7,words/3+.3)  # 180 words/minute plus acquisition time
        length=track['end']-track['start']
        i=int(np.argmin(np.abs(times-track['start'])))
        if words and length+step*.5<needed:
            add('text-too-brief',i,round(length,3),round(needed,3),where=track.get('text','text')[:120])
        for b in track.get('bounds',[]):
            if b['at']<track['start']+needed and (b.get('cut') or b['x']<0 or b['y']<0 or b['x']+b['w']>width or b['y']+b['h']>height):
                j=int(np.argmin(np.abs(times-b['at'])))
                add('text-leaves-frame',j,'text exits before reading time',round(needed,3),where=track.get('text','text')[:120]);break
    unknown=[]
    if unobserved:unknown.append(unobserved)
    if not text_tracks:unknown.append('No observed text tracks: reading time and text exits unknown')
    # Missing semantic tracks do not claim a comprehensive visual pass.
    return report(rows,source='decoded-pixels',started=began,complete=not unknown,unknown=unknown,
                  frames=count,deliverySize={'width':width,'height':height},**(extra or {}),
                  textTracks=[{k:t.get(k) for k in ('text','wordCount','wordCountSource','start','end')} for t in text_tracks])


def review_frames(clip, *, text_tracks=(), moves=(), on_purpose=()):
    """Model-free defects in decoded delivery frames; supplied tracks are observations.

    Text tracks: {text,start,end,bounds:[{at,x,y,w,h}]}; moves: [{start,end}].
    A designed still and a hard cut are unusual outside an observed move.
    """
    began=time.perf_counter()
    if len(clip['frames'])<2:
        return judge(dict(means=[0]*len(clip['frames']),std=[],d1=[],d2=[]),clip['times'],width=clip['width'],
                     height=clip['height'],duration=float(clip.get('duration',0)),moves=moves,on_purpose=on_purpose)
    return judge(frame_features(clip['frames']),clip['times'],width=clip['width'],height=clip['height'],
                 duration=float(clip.get('duration',0)),text_tracks=text_tracks,moves=moves,on_purpose=on_purpose,
                 unobserved=None if clip.get('complete',True) else 'Decode budget ended: unobserved suffix remains unchecked',
                 began=began)


def review_video(path, *, text_tracks=(), moves=(), on_purpose=(), seconds=300.0, window_bytes=120_000_000):
    """Review the whole video, streamed window by window: every delivered frame is measured, memory stays at one
    window, and the rules run once over the whole clip's numbers. A tail is left unchecked only when the time
    budget or the decoder stops it, and the result then says so with the second it stopped at."""
    import numpy as np
    from .perception_video import stream, observed_text_tracks
    began=time.perf_counter()
    status={};parts=[];stamps=[];segments=[];carry=None;text={}
    for window in stream(path,status=status,seconds=seconds,window_bytes=window_bytes):
        features=frame_features(window['frames'],carry);carry=features.pop('tail')
        parts.append(features);stamps.append(window['times']);segments.append(np.full(len(window['times']),len(parts)))
        if not text_tracks:
            # Burned-in text is followed at about 10 frames a second: reading time is judged in tenths of a second.
            gaps=np.diff(window['times']);step=float(np.median(gaps)) if len(gaps) else .1
            every=max(1,int(round(.1/step))) if step>0 else 1
            pick=np.arange((-window['index'])%every,len(window['times']),every)
            if len(pick):observed_text_tracks(dict(window,frames=window['frames'][pick],times=window['times'][pick]),state=text)
        del window
    joined={k:np.concatenate([p[k] for p in parts]) for k in ('means','std','d1','d2','centres')}
    tracks=list(text_tracks) or text.get('tracks',[])
    return judge(joined,np.concatenate(stamps),width=status['width'],height=status['height'],
                 duration=float(status.get('duration') or 0),text_tracks=tracks,moves=moves,on_purpose=on_purpose,
                 segments=np.concatenate(segments),unobserved=status['unobserved'],began=began,
                 extra={'observedSeconds':round(status['observedSeconds'],3),'durationSeconds':round(float(status.get('duration') or 0),3),
                        'windows':len(parts),'wholeVideo':status['complete']})


def review(path, *, text_tracks=(), moves=(), on_purpose=()):
    return review_video(path,text_tracks=text_tracks,moves=moves,on_purpose=on_purpose)

FRAME_LOGGER = """(() => {
  if (window.__motion) return;
  const m = window.__motion = { frames: [], long: [], events: [], inputs: [], origin: performance.timeOrigin };
  for (const type of ["pointerdown", "keydown", "wheel"]) addEventListener(type, e => m.inputs.push({ type, at: performance.timeOrigin + e.timeStamp }), { capture: true, passive: true });
  const loop = ts => { if (m.frames.length < 200000) m.frames.push(performance.timeOrigin + ts); requestAnimationFrame(loop); };
  requestAnimationFrame(loop);
  try { new PerformanceObserver(list => { for (const e of list.getEntries()) m.long.push({ at: performance.timeOrigin + e.startTime, ms: e.duration }); })
    .observe({ type: "longtask", buffered: true }); } catch {}
  try { new PerformanceObserver(list => { for (const e of list.getEntries()) m.events.push({ name: e.name, at: performance.timeOrigin + e.startTime,
      ms: e.duration, waited: e.processingStart - e.startTime }); }).observe({ type: "event", buffered: true, durationThreshold: 16 }); } catch {}
})();"""


# ---------------------------------------------------------------------------------------------------- storage

def store(root) -> Path:
    folder = Path(root) / ".neyvia" / "motion-review"
    folder.mkdir(parents=True, exist_ok=True)
    return folder


def _root(service) -> Path:
    if isinstance(service, (str, Path)):
        return Path(service)
    from .neyvia_rea import state_root
    return state_root(service)


def _new(root, kind: str, label: str) -> tuple[str, Path]:
    stamp = time.strftime("%Y%m%d-%H%M%S")
    slug = "".join(ch if ch.isalnum() or ch in "-_" else "-" for ch in (label or kind))[:40].strip("-") or kind
    rid = f"{stamp}-{slug}-{uuid.uuid4().hex[:6]}"
    folder = (store(root) / rid).resolve()
    (folder / "frames").mkdir(parents=True)
    return rid, folder


def _load(root, rid: str) -> dict:
    if not rid or any(part in rid for part in ("/", "\\", "..")):
        raise ValueError("Give the id of a motion recording.")
    path = store(root) / rid / "timing.json"
    if not path.is_file():
        raise ValueError(f"No motion recording {rid}")
    return json.loads(path.read_text(encoding="utf-8"))


def ffmpeg() -> str | None:
    found = os.environ.get("NEYVIA_FFMPEG") or shutil.which("ffmpeg")
    if found:
        return found
    for candidate in Path.home().glob("Documents/Codex/*/*/work/ffmpeg-portable/*/bin/ffmpeg.exe"):
        return str(candidate)
    return None


def every_frame(run, command: list[str]):
    """Run an ffmpeg command with ``-fps_mode``. Before 5.1 ffmpeg knew that option only as ``-vsync``, and ffmpeg 9 no longer
    knows that name; the values are the same."""
    done = run(command)
    said = done.stderr if isinstance(done.stderr, str) else (done.stderr or b"").decode("utf-8", "replace")
    if done.returncode and "option" in said and "fps_mode" in said:
        done = run(["-vsync" if part == "-fps_mode" else part for part in command])
    return done


# ---------------------------------------------------------------------------------------------------- numbers

def machine_load() -> dict:
    """How busy this PC was while recording: a recording on a loaded PC is noisy and says so."""
    try:
        import psutil
        return {"cpuPercent": psutil.cpu_percent(interval=0.5), "memoryPercent": psutil.virtual_memory().percent,
                "busy": psutil.cpu_percent(interval=None) > 70}
    except Exception:  # noqa: BLE001 - psutil missing: the load is unknown, not zero
        return {}


def gap_stats(times: list[float]) -> dict:
    gaps = [b - a for a, b in zip(times, times[1:]) if b >= a]
    if not gaps:
        return {"frames": len(times), "gaps": 0}
    ordered = sorted(gaps)
    return {"frames": len(times), "gaps": len(gaps), "medianMs": round(statistics.median(gaps), 2),
            "p95Ms": round(ordered[min(len(ordered) - 1, int(len(ordered) * 0.95))], 2), "worstMs": round(ordered[-1], 2),
            "over16": sum(gap > 16.7 + 2 for gap in gaps), "over33": sum(gap > 33.4 for gap in gaps), "over50": sum(gap > 50 for gap in gaps)}


def _sample(image):
    from PIL import Image
    return image.convert("L").resize((320, 200), Image.BILINEAR)


def _changed(a, b) -> int:
    from PIL import ImageChops
    if a is None or b is None:
        return 64000   # the first picture always counts
    return sum(ImageChops.difference(a, b).point(lambda v: 255 if v > 10 else 0).histogram()[255:])


def visible_changes(frames: list[dict]) -> list[dict]:
    """The frames whose picture differs from the one before (by more than a few stray pixels)."""
    from PIL import Image
    kept, previous = [], None
    for row in frames:
        picture = _sample(Image.open(row["file"]))
        pixels = _changed(previous, picture)
        if pixels >= CHANGE_PIXELS:
            kept.append({**row, "changed": pixels})
        previous = picture
    return kept


def window_summary(start: float, end: float, raf: list[float], changes: list[dict], long: list[dict], events: list[dict],
                   inputs: list[dict] | None = None) -> dict:
    inside = [t for t in raf if start <= t <= end]
    seen = [row["t"] for row in changes if start <= row["t"] <= end]
    pressed = [row for row in inputs or [] if start <= row["at"] <= end]
    after = [t for t in seen if pressed and t >= pressed[0]["at"]]
    return {"ms": round(end - start, 1), "frameClock": gap_stats(inside),
            "firstChangeMs": round(seen[0] - start, 1) if seen else None,
            "input": pressed[0]["type"] if pressed else None,
            "fromInputMs": round(after[0] - pressed[0]["at"], 1) if after else None,
            "changeCadence": gap_stats(seen), "visibleChanges": len(seen),
            "longTasks": [{"atMs": round(row["at"] - start, 1), "ms": round(row["ms"], 1)} for row in long if start <= row["at"] <= end],
            "slowInput": [{"name": row["name"], "atMs": round(row["at"] - start, 1), "ms": round(row["ms"], 1)}
                          for row in events if start <= row["at"] <= end and row["ms"] >= 50]}


# ---------------------------------------------------------------------------------------------------- pictures

def contact_sheet(frames: list[dict], out: Path, zero: float, title: str, cells: int = 24, width: int = 320) -> str | None:
    from PIL import Image, ImageDraw
    if not frames:
        return None
    step = max(1, len(frames) // cells)
    chosen = frames[::step][:cells]
    first = Image.open(chosen[0]["file"])
    height = round(first.height * width / first.width)
    cols = 4
    rows = (len(chosen) + cols - 1) // cols
    sheet = Image.new("RGB", (cols * width, rows * (height + 22) + 26), (16, 20, 18))
    draw = ImageDraw.Draw(sheet)
    draw.text((8, 6), title[:120], fill=(220, 235, 225))
    for index, row in enumerate(chosen):
        x, y = (index % cols) * width, 26 + (index // cols) * (height + 22)
        sheet.paste(Image.open(row["file"]).convert("RGB").resize((width, height)), (x, y))
        draw.text((x + 6, y + height + 4), f"{(row['t'] - zero) / 1000:7.3f} s", fill=(160, 220, 180))
    sheet.save(out)
    return str(out)


def frames_video(frames: list[dict], out: Path) -> str | None:
    """The changed pictures as a video at their real timing (ffmpeg concat with each frame's own duration)."""
    tool = ffmpeg()
    if not tool or len(frames) < 2:
        return None
    listing = out.with_suffix(".txt")
    lines = []
    for row, after in zip(frames, frames[1:] + [None]):
        duration = max(0.001, ((after["t"] if after else row["t"] + 500) - row["t"]) / 1000)
        lines += [f"file '{Path(row['file']).resolve().as_posix()}'", f"duration {duration:.4f}"]
    lines.append(f"file '{Path(frames[-1]['file']).resolve().as_posix()}'")
    listing.write_text("\n".join(lines) + "\n", encoding="utf-8")
    done = subprocess.run([tool, "-v", "error", "-y", "-f", "concat", "-safe", "0", "-i", str(listing), "-vf",
                           "fps=60,scale=trunc(iw/2)*2:trunc(ih/2)*2,format=yuv420p", "-c:v", "libx264", "-preset", "veryfast", str(out)],
                          capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=600, creationflags=0x08000000 if os.name == "nt" else 0)
    return str(out) if done.returncode == 0 and out.is_file() else None


# ---------------------------------------------------------------------------------------------------- record

def _loopback(url: str) -> None:
    host = (urlsplit(url).hostname or "").lower()
    if urlsplit(url).scheme not in ("http", "https") or host not in ("127.0.0.1", "localhost", "::1"):
        raise ValueError("Motion review records this PC's own pages only (http://127.0.0.1:<port>/...).")


def trace_pictures(trace: dict, marks: list[dict], folder: Path) -> list[dict]:
    """Screenshots from a Chrome trace, put on the page's clock through the step marks (performance.mark)."""
    events = trace.get("traceEvents", trace if isinstance(trace, list) else [])
    offsets = []
    for event in events:
        name = str(event.get("name") or "")
        if name.startswith("motion-step-") and "ts" in event and event.get("ph") in ("R", "I", "i", "b", "n"):
            number = int(name.rsplit("-", 1)[1])
            mark = next((row for row in marks if row["step"] == number), None)
            if mark:
                offsets.append(mark["at"] - event["ts"] / 1000)
    offset = statistics.median(offsets) if offsets else None
    shots = []
    for event in sorted((e for e in events if e.get("name") == "Screenshot" and (e.get("args") or {}).get("snapshot")), key=lambda e: e["ts"]):
        if len(shots) >= MAX_FRAMES or offset is None:
            break
        path = folder / "frames" / f"{len(shots):05d}.jpg"
        path.write_bytes(base64.b64decode(event["args"]["snapshot"]))
        shots.append({"t": event["ts"] / 1000 + offset, "file": str(path)})
    return shots


def record(root, args: dict) -> dict:
    from .installed_browser import sync_playwright
    url = str(args["url"])
    _loopback(url)
    steps = list(args.get("steps") or [{"do": "wait", "ms": 3000}])
    phone = args.get("viewport") == "phone"
    rid, folder = _new(root, "record", args.get("label") or "recording")
    marks: list[dict] = []
    began = time.time()
    args = {**args, "_machine": machine_load()}
    with sync_playwright() as playwright:
        try:
            browser = playwright.chromium.launch(headless=True, channel="chrome", args=["--mute-audio", "--no-first-run"])
        except Exception:  # noqa: BLE001 - no installed Chrome: Playwright's own headless Chromium
            browser = playwright.chromium.launch(headless=True, args=["--mute-audio"])
        context = browser.new_context(viewport={"width": 390, "height": 844} if phone else {"width": 1440, "height": 900},
                                      device_scale_factor=2 if phone else 1, is_mobile=phone, has_touch=phone)
        try:
            base = f"{urlsplit(url).scheme}://{urlsplit(url).netloc}"
            if args.get("signIn", True):
                try:
                    context.request.post(base + "/api/auth/local-session", data={}, timeout=15000)
                except Exception:  # noqa: BLE001 - a page without Neyvia's sign-in is recorded as it is
                    pass
            if args.get("storage"):
                context.add_init_script("(() => { const s = %s; for (const k in s) localStorage.setItem(k, typeof s[k] === 'string' ? s[k] : JSON.stringify(s[k])); })()"
                                        % json.dumps(args["storage"]))
            context.add_init_script(FRAME_LOGGER)
            page = context.new_page()
            from .local_browser_authority import hold_requests
            hold_requests(page)
            logged = {"frames": [], "long": [], "events": [], "inputs": []}

            def collect():
                got = page.evaluate("() => { const m = window.__motion; if (!m) return null; const out = {frames: m.frames, long: m.long, events: m.events, inputs: m.inputs};"
                                    " m.frames = []; m.long = []; m.events = []; m.inputs = []; return out; }") or {}
                for key in logged:
                    logged[key] += got.get(key) or []

            page.goto(url, wait_until="domcontentloaded", timeout=120000)
            # Chrome's own trace screenshots (what DevTools' Performance panel shows): one picture per drawn frame that
            # changed, each with the compositor's time. No callbacks into this driver, so recording does not slow the page.
            browser.start_tracing(page=page, screenshots=True, categories=["disabled-by-default-devtools.screenshot", "blink.user_timing"])
            for number, step in enumerate(steps):
                if time.time() - began > MAX_SECONDS:
                    raise TimeoutError(f"stopped after {MAX_SECONDS} s")
                at = page.evaluate("n => { performance.mark('motion-step-' + n); return performance.timeOrigin + performance.now(); }", number)
                kind = step["do"]
                if kind == "goto":
                    _loopback(step.get("url") or url)
                    collect()
                    page.goto(step.get("url") or url, wait_until="domcontentloaded", timeout=120000)
                elif kind == "click":
                    page.locator(step["selector"]).first.click(timeout=step.get("ms") or 30000)
                elif kind == "type":
                    if step.get("selector"):
                        page.locator(step["selector"]).first.click(timeout=30000)
                    page.keyboard.type(step.get("text") or "", delay=step.get("delay", 30))
                elif kind == "press":
                    page.keyboard.press(step.get("key") or "Enter")
                elif kind == "wait":
                    page.wait_for_timeout(step.get("ms", 1000))
                elif kind == "waitFor":
                    page.wait_for_selector(step["selector"], timeout=step.get("ms") or 60000)
                elif kind == "scroll":
                    page.mouse.wheel(0, step.get("dy", 600))
                marks.append({"step": number, "do": kind, "name": step.get("name") or kind, "at": at})
            page.wait_for_timeout(300)
            collect()
            trace = json.loads(browser.stop_tracing())
        finally:
            context.close()
            browser.close()
    shots = trace_pictures(trace, marks, folder)
    return _finish(root, rid, folder, "record", args, shots, marks, logged)


def _finish(root, rid, folder, kind, args, shots, marks, logged) -> dict:
    shots.sort(key=lambda row: row["t"])
    changes = visible_changes(shots)
    end = max([shots[-1]["t"] if shots else 0] + [row["at"] for row in marks] + (logged["frames"][-1:] if logged["frames"] else [])) + 1
    windows = []
    for index, mark in enumerate(marks):
        stop = marks[index + 1]["at"] if index + 1 < len(marks) else end
        windows.append({"step": mark["step"], "do": mark["do"], "name": mark["name"],
                        **window_summary(mark["at"], stop, logged["frames"], changes, logged["long"], logged["events"], logged.get("inputs"))})
    zero = marks[0]["at"] if marks else (changes[0]["t"] if changes else 0)
    whole = window_summary(zero, end, logged["frames"], changes, logged["long"], logged["events"], logged.get("inputs"))
    receipt = {"schema": "neyvia.motion-review.v1", "id": rid, "kind": kind, "label": args.get("label") or "",
               "source": args.get("url") or args.get("path"), "viewport": args.get("viewport") or ("video" if kind == "import" else "desktop"),
               "recordedAt": time.strftime("%Y-%m-%dT%H:%M:%S"), "pictures": len(shots), "visibleChanges": len(changes),
               "whole": whole, "steps": windows,
               "changes": [{"t": round(row["t"] - zero, 1), "file": Path(row["file"]).name, "changed": row["changed"]} for row in changes],
               "frameClock": [round(t - zero, 2) for t in logged["frames"] if t >= zero],
               "longTasks": logged["long"], "slowInput": [row for row in logged["events"] if row["ms"] >= 50],
               "zero": zero, "folder": str(folder), "machine": args.get("_machine") or machine_load()}
    receipt["sheet"] = contact_sheet(changes or shots, folder / "sheet.png", zero, f"{rid}  ({len(changes)} visible changes)")
    receipt["video"] = frames_video(changes or shots, folder / "video.mp4")
    (folder / "timing.json").write_text(json.dumps(receipt, indent=1), encoding="utf-8")
    return {"ok": True, "id": rid, "whole": whole, "steps": windows, "sheet": receipt["sheet"], "video": receipt["video"],
            "receipt": str(folder / "timing.json")}


# ---------------------------------------------------------------------------------------------------- import

def import_video(root, args: dict) -> dict:
    tool = ffmpeg()
    if not tool:
        raise ValueError("ffmpeg is needed to read a video's frames and was not found (set NEYVIA_FFMPEG).")
    path = Path(args["path"]).expanduser().resolve()
    if not path.is_file():
        raise ValueError(f"No video at {path}")
    rid, folder = _new(root, "import", args.get("label") or path.stem)
    cut = (["-ss", str(args["start"])] if args.get("start") else []) + (["-t", str(args["seconds"])] if args.get("seconds") else [])
    # Every frame the file holds, with its own presentation time (showinfo prints pts_time per frame).
    done = every_frame(lambda command: subprocess.run(command, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=1800,
                                                      creationflags=0x08000000 if os.name == "nt" else 0),
                       [tool, "-v", "info", "-y", *cut, "-i", str(path), "-vf", "scale=960:-2,showinfo", "-fps_mode", "passthrough", "-q:v", "4",
                        str(folder / "frames" / "%05d.jpg")])
    times = [float(part.split("pts_time:")[1].split()[0]) for part in done.stderr.splitlines() if "pts_time:" in part]
    files = sorted((folder / "frames").glob("*.jpg"))
    if not files:
        raise ValueError("No frames could be read from that video: " + done.stderr[-300:])
    shots = [{"t": (times[i] if i < len(times) else i / 30) * 1000, "file": str(file)} for i, file in enumerate(files)]
    marks = [{"step": 0, "do": "video", "name": "whole video", "at": shots[0]["t"]}]
    return _finish(root, rid, folder, "import", {**args, "path": str(path)}, shots, marks, {"frames": [], "long": [], "events": [], "inputs": []})


# ---------------------------------------------------------------------------------------------------- compare

def compare(root, args: dict) -> dict:
    a, b = _load(root, args["a"]), _load(root, args["b"])
    rid, folder = _new(root, "compare", args.get("label") or f"{a['label'] or 'a'}-vs-{b['label'] or 'b'}")

    def numbers(rec):
        whole = rec["whole"]
        return {"label": rec["label"] or rec["id"], "kind": rec["kind"], "firstChangeMs": whole.get("firstChangeMs"),
                "changeCadenceMedianMs": whole["changeCadence"].get("medianMs"), "changeCadenceWorstMs": whole["changeCadence"].get("worstMs"),
                "visibleChanges": whole.get("visibleChanges"), "frameGapMedianMs": whole["frameClock"].get("medianMs"),
                "frameGapWorstMs": whole["frameClock"].get("worstMs"), "framesOver50": whole["frameClock"].get("over50"),
                "longTasks": len(rec.get("longTasks") or []), "machine": rec.get("machine") or {}, "steps": [{k: step.get(k) for k in ("name", "ms", "firstChangeMs", "input", "fromInputMs")} for step in rec["steps"]]}

    table = {"a": numbers(a), "b": numbers(b)}
    video = None
    tool = ffmpeg()
    if tool and a.get("video") and b.get("video"):
        out = folder / "side-by-side.mp4"
        done = subprocess.run([tool, "-v", "error", "-y", "-i", a["video"], "-i", b["video"], "-filter_complex",
                               "[0:v]scale=-2:720,setsar=1[l];[1:v]scale=-2:720,setsar=1[r];[l][r]hstack=inputs=2:shortest=0,format=yuv420p",
                               "-c:v", "libx264", "-preset", "veryfast", str(out)], capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=900,
                              creationflags=0x08000000 if os.name == "nt" else 0)
        video = str(out) if done.returncode == 0 else None
    sheet = None
    if a.get("sheet") and b.get("sheet"):
        from PIL import Image
        left, right = Image.open(a["sheet"]), Image.open(b["sheet"])
        height = max(left.height, right.height)
        both = Image.new("RGB", (left.width + right.width + 12, height), (16, 20, 18))
        both.paste(left, (0, 0)); both.paste(right, (left.width + 12, 0))
        both.save(folder / "side-by-side.png")
        sheet = str(folder / "side-by-side.png")
    receipt = {"schema": "neyvia.motion-compare.v1", "id": rid, "a": a["id"], "b": b["id"], "numbers": table, "video": video, "sheet": sheet,
               "comparedAt": time.strftime("%Y-%m-%dT%H:%M:%S"),
               "note": "First visible change and change cadence come from each recording's pictures; frame gaps only where the page's frame clock was recorded."}
    (folder / "timing.json").write_text(json.dumps({**receipt, "kind": "compare", "label": args.get("label") or "", "whole": {}, "steps": []}, indent=1), encoding="utf-8")
    return {"ok": True, **receipt}


def receipt(root, args: dict) -> dict:
    return {"ok": True, **_load(root, args["id"])}


def call(service, name: str, args: dict) -> dict:
    if os.environ.get("NEYVIA_MOTION_REVIEW", "1").strip().lower() in {"0", "off", "false", "no"}:
        raise ValueError("Motion review is switched off on this PC (NEYVIA_MOTION_REVIEW=0).")
    root = _root(service)
    if name == "motion.record":
        return record(root, args)
    if name == "motion.import":
        return import_video(root, args)
    if name == "motion.compare":
        return compare(root, args)
    if name == "motion.receipt":
        return receipt(root, args)
    raise ValueError(f"Unknown motion tool {name}")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("action", choices=["record", "import", "compare", "receipt"])
    parser.add_argument("--root", default=os.environ.get("NEYVIA_UI_STATE_ROOT") or ".")
    parser.add_argument("--url"); parser.add_argument("--steps"); parser.add_argument("--viewport", default="desktop")
    parser.add_argument("--label", default=""); parser.add_argument("--path"); parser.add_argument("--start", type=float)
    parser.add_argument("--seconds", type=float); parser.add_argument("--a"); parser.add_argument("--b"); parser.add_argument("--id")
    parser.add_argument("--storage")
    ns = parser.parse_args()
    args = {key: value for key, value in vars(ns).items() if value not in (None, "") and key not in ("action", "root")}
    if ns.steps:
        args["steps"] = json.loads(Path(ns.steps).read_text(encoding="utf-8")) if Path(ns.steps).is_file() else json.loads(ns.steps)
    if ns.storage:
        args["storage"] = json.loads(ns.storage)
    result = call(ns.root, "motion." + ns.action, args)
    print(json.dumps(result, indent=1, default=str))
    return 0 if result.get("ok") else 1


if __name__ == "__main__":
    raise SystemExit(main())
