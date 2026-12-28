"""Demo clips recorded when a feature lands (plan 40 idea 57).

When a change lands (the merge desk's Accept, or a release that includes it), Neyvia records a short clip of the
feature from its proof path, in a hidden headless browser signed in to this same service, and attaches it to the
landing's chat as its finish card. The clip is proof and trailer material at once.

Proof paths are recipes in config/clip_recipes.json: one per user-visible feature, the files that make it, and the
steps a person takes to see it (open, click, wait, scroll, press). A landing records every recipe whose files it
touched. A landing in another project (not a Neyvia checkout) records the landing chat itself, plus the project's
own recipe in <project>/.neyvia/clip.json when it has one. Whoever wrote the project wrote that recipe, so it runs only
in the project's own app, through the preview that is open for it, and never on a page of Neyvia or with a sign-in.

Each clip is an mp4 without sound, a poster frame and a receipt in the shared demo-clip schema
(neyvia.demo-clip.v1, so feature_clips.verified_clip accepts it), stored under <state>/.neyvia/landing-clips/.
Nothing appears on screen, nothing is sent anywhere, and a failed recording never blocks or undoes the landing:
the landing record says what failed.

Switch: off until <state>/.neyvia/landing-clips.json says {"on": true} (or NEYVIA_LANDING_CLIPS=1); NEYVIA_LANDING_CLIPS=0
always wins. The CLI below records on request whatever the switch says.
  python -m grant_agent.landing_clips release --state <root> --origin http://127.0.0.1:<port> --base <commit> [--head HEAD]
  python -m grant_agent.landing_clips feature --state <root> --origin ... --feature 58 [--feature 59 ...]
"""
from __future__ import annotations

import argparse
import fnmatch
import hashlib
import json
import os
import re
import shutil
import subprocess
import threading
import time
import uuid
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

SCHEMA = "neyvia.demo-clip.v1"
LANDING_SCHEMA = "neyvia.landing-clips.v1"
ROOT = Path(__file__).resolve().parents[2]
RECIPES = ROOT / "config" / "clip_recipes.json"
STEP_KINDS = {"open", "click", "wait", "waitFor", "press", "scroll", "type", "hover", "viewport"}
LEAD_KEPT = 1.5  # seconds of the ready page kept before the first step that shows something
MAX_SECONDS = 60
VIEWPORTS = {"desktop": {"width": 1440, "height": 900}, "phone": {"width": 390, "height": 844}}

_ORIGIN: dict[str, Any] = {"origin": None, "root": None}
_LOCK = threading.Lock()   # one recording at a time per service: a hidden browser is ~300 MB


def enabled(state_root: Path | None = None) -> bool:
    """Off by default (2 Nov release): on only when this PC's state says so, or NEYVIA_LANDING_CLIPS=1."""
    env = os.environ.get("NEYVIA_LANDING_CLIPS", "").strip().lower()
    if env:
        return env not in {"0", "false", "off", "no"}
    try:
        flag = Path(state_root) / ".neyvia" / "landing-clips.json" if state_root else None
        return bool(flag and flag.is_file() and json.loads(flag.read_text(encoding="utf-8")).get("on") is True)
    except (OSError, ValueError, AttributeError):
        return False


def set_origin(origin: str, root: Path | None = None) -> None:
    """Called once by the service when it starts listening: where the hidden browser finds this service."""
    _ORIGIN.update(origin=origin.rstrip("/"), root=Path(root) if root else None)


def store(state_root: Path) -> Path:
    path = Path(state_root) / ".neyvia" / "landing-clips"
    path.mkdir(parents=True, exist_ok=True)
    return path


# --------------------------------------------------------------------------- recipes (proof paths)


def recipes(path: Path = RECIPES) -> list[dict]:
    data = json.loads(Path(path).read_text(encoding="utf-8")) if Path(path).exists() else {"recipes": []}
    return [clean_recipe(row) for row in data.get("recipes") or []]


def clean_recipe(row: dict) -> dict:
    steps = []
    for step in row.get("steps") or []:
        if not isinstance(step, dict) or len(step) != 1 or next(iter(step)) not in STEP_KINDS:
            raise ValueError(f"Recipe {row.get('feature')}: unknown step {step}")
        steps.append(step)
    if not steps:
        raise ValueError(f"Recipe {row.get('feature')} has no steps")
    return {"feature": str(row.get("feature") or ""), "title": str(row.get("title") or "")[:200], "files": list(row.get("files") or []),
            "device": row.get("device") if row.get("device") in VIEWPORTS else "desktop", "needs": row.get("needs") or {},
            "steps": steps}


def matching(landed: list[str], rows: list[dict]) -> list[dict]:
    """Recipes whose files the landing touched (glob patterns, paths relative to the repository)."""
    files = [str(name).replace("\\", "/").lstrip("./") for name in landed]
    return [row for row in rows if any(fnmatch.fnmatch(name, pattern) for name in files for pattern in row["files"])]


def is_neyvia_checkout(folder: Path) -> bool:
    folder = Path(folder)
    return (folder / "src" / "grant_agent").is_dir() and (folder / "config" / "clip_recipes.json").is_file()


def checkout_recipes(folder: Path) -> list[dict]:
    """The recipes for a landing in a Neyvia checkout. They click and type in Neyvia signed in as the owner, so they come
    from the checkout this program runs from, and for any folder that only looks like one from the program itself."""
    from .native_access import is_program_folder
    return recipes(Path(folder) / "config" / "clip_recipes.json") if is_program_folder(folder) else recipes()


def landing_recipe(session_id: str, project: Path | None) -> list[dict]:
    """A landing outside Neyvia: the landing chat with its accepted change, and the project's own recipe if any."""
    rows = [{"feature": "landing", "title": "What landed, in its chat", "files": [], "device": "desktop", "needs": {},
             "steps": [{"open": "/control?chat={session}"}, {"waitFor": "[data-work-plan], .nx-thread"}, {"wait": 1500},
                       {"scroll": "[data-landing-clips], [data-work-plan]"}, {"wait": 2500}]}]
    own = Path(project) / ".neyvia" / "clip.json" if project else None
    if own and own.is_file():
        from .project_privacy import read_plain
        try:
            rows.append({**clean_recipe({**json.loads(read_plain(own, follow=True)), "feature": "project", "needs": {}}), "inProject": True})
        except (ValueError, TypeError, AttributeError, OSError) as error:
            rows.append({"feature": "project", "error": f"The project's clip recipe could not be read: {error}"})
    return rows


# --------------------------------------------------------------------------- recording


NO_PREVIEW = ("The project's own clip was not recorded, because the project's app was not open beside a chat. Open its preview "
              "before you accept the next change.")


def open_preview(state_root: Path, project: Path):
    """The open preview of this project's app, or None. A preview belongs to a chat of this project, and its proxy shows
    only the server that runs in the project's folder."""
    from .project_preview import _LOCK as lock, _PREVIEWS
    project, root = Path(project).resolve(), Path(state_root).resolve()
    with lock:
        return next((row for row in _PREVIEWS.values() if row.root.resolve() == root and row.project.resolve().is_relative_to(project)), None)


def _ffmpeg() -> str | None:
    return shutil.which("ffmpeg")


def _blank(png: Path) -> bool:
    try:
        from PIL import Image, ImageStat
        with Image.open(png) as image:
            stat = ImageStat.Stat(image.convert("L"))
        return stat.stddev[0] < 2.0
    except Exception:  # noqa: BLE001 - unreadable poster counts as blank
        return True


def _locator(page, target: str):
    """A step target: 'text=…', 'role=button[name=…]' or a CSS selector; the first visible match."""
    match = re.fullmatch(r"role=(\w+)\[name=(.+)\]", target)
    if match:
        return page.get_by_role(match.group(1), name=match.group(2)).first
    if target.startswith("text="):
        return page.get_by_text(target[5:], exact=True).first
    return page.locator(target).first


def _run_step(page, origin: str, step: dict, context: dict, *, neyvia: bool = True) -> dict:
    kind, value = next(iter(step.items()))
    if isinstance(value, str):
        value = value.replace("{session}", context.get("session") or "")
    if kind == "open":
        if not str(value).startswith("/"):
            raise ValueError("A clip only opens pages of this Neyvia service" if neyvia else
                             "A project's clip only opens pages of its own app, such as /settings")
        page.goto(origin + value, wait_until="domcontentloaded", timeout=60000)
        try:
            if neyvia:
                page.get_by_role("button", name="Skip setup").click(timeout=1500)
                page.goto(origin + value, wait_until="domcontentloaded", timeout=60000)
        except Exception:  # noqa: BLE001 - no first-run screen
            pass
    elif kind == "click":
        _locator(page, value).click(timeout=20000)
    elif kind == "hover":
        _locator(page, value).hover(timeout=20000)
    elif kind == "waitFor":
        page.locator(value).first.wait_for(state="visible", timeout=60000)
    elif kind == "wait":
        page.wait_for_timeout(min(int(value), 8000))
    elif kind == "press":
        page.keyboard.press(str(value))
    elif kind == "type":
        target, text = value
        _locator(page, target).fill(str(text), timeout=20000)
    elif kind == "scroll":
        _locator(page, value).scroll_into_view_if_needed(timeout=20000)
    elif kind == "viewport":
        page.set_viewport_size(VIEWPORTS[value])
    return {"kind": kind, "value": value if not isinstance(value, list) else value[0], "at": round(time.monotonic(), 2)}


def _stay_in_app(asked, app: str, neyvia: str) -> None:
    """The browser follows a redirect of the app's server without asking, while a step still waits for its button. So
    nothing in that window may talk to Neyvia, whose page signs in by itself on this computer, or work outside the app."""
    from .project_preview import _same_origin
    request = asked.request
    try:
        to_neyvia = urlsplit(request.url).port == urlsplit(neyvia).port
        if request.is_navigation_request():
            stop = to_neyvia and request.frame.parent_frame is not None  # the window itself: _bound_context stops and notes it
        else:
            shown = request.frame.page.main_frame.url
            stop = to_neyvia or shown != "about:blank" and not _same_origin(shown, app)
    except Exception:  # noqa: BLE001 - whose request this is cannot be told
        stop = True
    if stop:
        asked.abort("blockedbyclient")
    else:
        asked.fallback()


def record(state_root: Path, origin: str, recipe: dict, *, context: dict | None = None, landing: dict | None = None,
           commit: str | None = None, preview=None) -> dict:
    """Record one recipe against the service at `origin` in hidden headless Chrome; returns the receipt. With ``preview``
    (project_preview.Preview) the recipe is a project's own: it sees that preview's page and nothing else, not signed in."""
    if recipe.get("inProject") and preview is None:
        raise ValueError(NO_PREVIEW)
    if preview is not None:
        from .project_preview import _bound_context, _same_origin
        if not preview.owned():
            raise ValueError(preview.refusal())
        neyvia, origin = origin, "http://" + preview.own_hosts[0]
    from .installed_browser import installed_playwright
    context = context or {}
    folder = store(state_root)
    clip_id = f"clip-{time.strftime('%Y%m%d-%H%M%S')}-{recipe['feature']}-{uuid.uuid4().hex[:4]}"
    raw = folder / (clip_id + "-raw")
    size = VIEWPORTS[recipe["device"]]
    done, error = [], None
    filmed = ended = time.monotonic()
    lead = 0.0
    with _LOCK, installed_playwright() as playwright:
        browser = playwright.chromium.launch(args=["--disable-gpu"])
        try:
            options = {"viewport": size, "device_scale_factor": 1, "is_mobile": recipe["device"] == "phone",
                       "has_touch": recipe["device"] == "phone", "record_video_dir": str(raw), "record_video_size": size}
            if preview is not None:
                ctx, blocked = _bound_context(browser, origin, service_workers="block", **options)
                ctx.route("**/*", lambda asked: _stay_in_app(asked, origin, neyvia))
            else:
                ctx, blocked = browser.new_context(**options), []
                if not ctx.request.post(origin + "/api/auth/local-session", data={}).ok:
                    raise RuntimeError("The hidden browser could not sign in to this service")
            page = ctx.new_page()
            filmed = time.monotonic()  # the video starts with the page
            try:
                for index, step in enumerate(recipe["steps"]):
                    if time.monotonic() - filmed - lead > MAX_SECONDS:
                        raise ValueError(f"A clip is at most {MAX_SECONDS} seconds")
                    done.append(_run_step(page, origin, step, context, neyvia=preview is None))
                    if blocked or preview is not None and page.url != "about:blank" and not _same_origin(page.url, origin):
                        raise ValueError("The page tried to leave the project's own app, so the clip was not kept")
                    if not lead and "waitFor" in step and index <= 3:
                        # The page is ready: the clip starts here, so a slow load on a busy PC is cut off, not counted
                        # (2 Nov: a real landing's clip was refused at 64 s, most of it the chat page loading).
                        lead = max(0.0, time.monotonic() - filmed - LEAD_KEPT)
                page.wait_for_timeout(600)
            except Exception as exc:  # noqa: BLE001 - kept in the receipt; the clip is refused below
                # Our own refusals (ValueError) are already plain sentences; anything else keeps its kind for the reader.
                error = str(exc)[:300] if isinstance(exc, ValueError) else f"{type(exc).__name__}: {str(exc)[:300]}"
            ended = time.monotonic()
            video = page.video
            ctx.close()
            webm = Path(video.path())
            video.last_frame(poster := folder / (clip_id + ".png"))
        finally:
            browser.close()
    ffmpeg = _ffmpeg()
    lead = lead if ffmpeg else 0.0  # without ffmpeg the webm is kept whole
    seconds = round(ended - filmed - lead, 2)
    mp4 = folder / (clip_id + ".mp4")
    if ffmpeg:
        subprocess.run([ffmpeg, "-y", "-loglevel", "error", *(["-ss", f"{lead:.2f}"] if lead else []), "-i", str(webm), "-an", "-r", "30", "-c:v", "libx264", "-pix_fmt", "yuv420p",
                        "-movflags", "+faststart", str(mp4)], check=True, timeout=180, stdin=subprocess.DEVNULL)
        subprocess.run([ffmpeg, "-y", "-loglevel", "error", "-sseof", "-0.6", "-i", str(mp4), "-frames:v", "1", str(poster)],
                       check=True, timeout=60, stdin=subprocess.DEVNULL)
        media = mp4
    else:
        media = folder / (clip_id + ".webm")
        webm.replace(media)
    shutil.rmtree(raw, ignore_errors=True)
    data = media.read_bytes()
    receipt = {"schema": SCHEMA, "id": clip_id, "featureId": recipe["feature"], "label": recipe["title"], "device": recipe["device"],
               "steps": done if error is None else [], "stepsAsked": len(recipe["steps"]), "error": error,
               "recordedAt": time.strftime("%Y-%m-%dT%H:%M:%S%z"), "seconds": seconds, "loadSecondsCut": round(lead, 2), "file": media.name,
               "poster": poster.name if poster.exists() else None, "bytes": len(data), "sha256": hashlib.sha256(data).hexdigest(),
               "audio": False, "posterBlank": _blank(poster) if poster.exists() else True,
               "engine": "this computer's own browser, hidden, recording " + ("this Neyvia service" if preview is None else "the project's own app"),
               "build": {"neyviaCommit": commit, "origin": origin, "landing": landing}}
    (folder / (clip_id + ".json")).write_text(json.dumps(receipt, indent=1), encoding="utf-8")
    return receipt


# --------------------------------------------------------------------------- landings


def _git(folder: Path, *args) -> str:
    from .git_look import run
    done = run(folder, *args, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=60, stdin=subprocess.DEVNULL)
    return done.stdout if done.returncode == 0 else ""


def landing_record(state_root: Path, landing: dict) -> Path:
    return store(state_root) / f"landing-{landing['id']}.json"


def record_landing(state_root: Path, origin: str, landing: dict) -> dict:
    """Record every clip a landing needs, in order; writes the landing record as it goes."""
    folder = Path(landing.get("cwd") or ROOT)
    if landing.get("recipes") is not None:
        wanted = landing["recipes"]
    elif is_neyvia_checkout(folder):
        wanted = matching(landing.get("files") or [], checkout_recipes(folder))
    else:
        wanted = landing_recipe(landing.get("sessionId") or "", folder)
    landing.update(state="recording", wanted=[row.get("feature") for row in wanted], clips=[], failed=[])
    path = landing_record(state_root, landing)
    path.write_text(json.dumps(landing, indent=1), encoding="utf-8")
    context = {"session": landing.get("sessionId")}
    for recipe in wanted:
        if recipe.get("error"):
            landing["failed"].append({"feature": recipe["feature"], "error": recipe["error"]})
            continue
        if (recipe.get("needs") or {}).get("session") and not context.get("session"):
            landing["failed"].append({"feature": recipe["feature"], "error": "This proof path opens a chat, and the landing named none."})
            continue
        try:
            preview = open_preview(state_root, folder) if recipe.get("inProject") else None
            receipt = record(state_root, origin, recipe, context={} if recipe.get("inProject") else context, commit=landing.get("commit"), preview=preview,
                             landing={"id": landing["id"], "kind": landing["kind"], "ref": landing.get("commit")})
        except Exception as exc:  # noqa: BLE001 - a failed recording never touches the landing itself
            landing["failed"].append({"feature": recipe["feature"], "error": str(exc)[:300] if isinstance(exc, ValueError) else f"{type(exc).__name__}: {str(exc)[:300]}"})
        else:
            (landing["clips"] if receipt.get("error") is None and not receipt.get("posterBlank") else landing["failed"]).append(
                {"feature": recipe["feature"], "clip": receipt["id"], "label": receipt["label"], "seconds": receipt["seconds"],
                 **({"error": receipt.get("error") or "The clip ends on a blank frame."} if receipt.get("error") or receipt.get("posterBlank") else {})})
        path.write_text(json.dumps(landing, indent=1), encoding="utf-8")
    landing.update(state="done", finishedAt=time.strftime("%Y-%m-%dT%H:%M:%S%z"))
    path.write_text(json.dumps(landing, indent=1), encoding="utf-8")
    return landing


def on_landing(*, kind: str, session_id: str | None, cwd: str | Path, commit: str | None, files: list[str],
               state_root: Path | None = None, origin: str | None = None, notify=None) -> dict | None:
    """Start recording a landing's clips in the background. Never raises: a landing is never blocked by its clip."""
    try:
        origin = origin or _ORIGIN["origin"]
        if not origin:
            return None
        from .ui_command_bus import state_root as resolve
        root = Path(state_root) if state_root else resolve(Path(_ORIGIN["root"] or ROOT))
        if not enabled(root):
            return None
        landing = {"schema": LANDING_SCHEMA, "id": time.strftime("%Y%m%d-%H%M%S") + "-" + uuid.uuid4().hex[:6], "kind": kind,
                   "sessionId": session_id, "cwd": str(cwd), "commit": commit, "files": list(files)[:400],
                   "startedAt": time.strftime("%Y-%m-%dT%H:%M:%S%z")}

        def work():
            try:
                record_landing(root, origin, landing)
            except Exception as exc:  # noqa: BLE001
                landing.update(state="failed", error=f"{type(exc).__name__}: {str(exc)[:300]}")
                landing_record(root, landing).write_text(json.dumps(landing, indent=1), encoding="utf-8")
            if notify:
                try:
                    notify(landing)
                except Exception:  # noqa: BLE001
                    pass
        threading.Thread(target=work, name="neyvia-landing-clips", daemon=True).start()
        return landing
    except Exception:  # noqa: BLE001 - the landing itself has already happened
        return None


def landings(state_root: Path, session_id: str | None = None, limit: int = 20) -> list[dict]:
    rows = []
    for path in sorted(store(state_root).glob("landing-*.json"), reverse=True):
        try:
            row = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if session_id and row.get("sessionId") != session_id:
            continue
        rows.append(row)
        if len(rows) >= limit:
            break
    return rows


NAME = re.compile(r"clip-[0-9]{8}-[0-9]{6}-[A-Za-z0-9_-]{1,40}-[0-9a-f]{4}\.(mp4|png|webm)")


def clip_file(state_root: Path, name: str) -> Path | None:
    """A clip's media file, only when a receipt in the store names it (no other path can be read)."""
    if not NAME.fullmatch(str(name or "")):
        return None
    folder = store(state_root)
    stem = name.rsplit(".", 1)[0]
    receipt = folder / f"{stem}.json"
    if not receipt.is_file():
        return None
    data = json.loads(receipt.read_text(encoding="utf-8"))
    if name not in {data.get("file"), data.get("poster")}:
        return None
    path = folder / name
    return path if path.is_file() else None


def serve_http(backend, handler, parsed, method: str) -> None:
    """GET /api/ui/landing-clips?session=<id> -> landings with their clips; GET /api/ui/landing-clips/file?name=… -> media."""
    from urllib.parse import parse_qs
    from .ui_command_bus import state_root
    from .web_backend import _json_response
    root = state_root(backend.root)
    query = parse_qs(parsed.query)
    if method != "GET":
        _json_response(handler, 405, {"ok": False, "error": "Read only"})
        return
    if parsed.path.endswith("/file"):
        path = clip_file(root, (query.get("name") or [""])[0])
        if path is None:
            _json_response(handler, 404, {"ok": False, "error": "No such clip"})
            return
        data = path.read_bytes()
        handler.send_response(200)
        handler.send_header("Content-Type", {"mp4": "video/mp4", "png": "image/png", "webm": "video/webm"}[path.suffix[1:]])
        handler.send_header("Content-Length", str(len(data)))
        handler.send_header("Cache-Control", "private, max-age=3600")
        handler.end_headers()
        handler.wfile.write(data)
        return
    session = (query.get("session") or [""])[0] or None
    rows = landings(root, session)
    for row in rows:
        for clip in row.get("clips") or []:
            receipt = store(root) / f"{clip['clip']}.json"
            if receipt.is_file():
                data = json.loads(receipt.read_text(encoding="utf-8"))
                clip.update(file=data.get("file"), poster=data.get("poster"), device=data.get("device"))
    _json_response(handler, 200, {"ok": True, "data": {"enabled": enabled(root), "landings": rows}})


# --------------------------------------------------------------------------- CLI: a release, or chosen features


def main(argv=None) -> None:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("mode", choices=("release", "feature"))
    parser.add_argument("--state", type=Path, required=True)
    parser.add_argument("--origin", required=True)
    parser.add_argument("--base")
    parser.add_argument("--head", default="HEAD")
    parser.add_argument("--repo", type=Path, default=ROOT)
    parser.add_argument("--feature", action="append", default=[])
    parser.add_argument("--session", default=None)
    args = parser.parse_args(argv)
    if "47881" in args.origin:
        raise SystemExit("Refusing the live service port")
    rows = recipes(args.repo / "config" / "clip_recipes.json")
    commit = _git(args.repo, "rev-parse", args.head).strip() or None
    if args.mode == "release":
        files = [line for line in _git(args.repo, "diff", "--name-only", f"{args.base}..{args.head}").splitlines() if line]
        wanted = matching(files, rows)
    else:
        files, wanted = [], [row for row in rows if row["feature"] in set(args.feature)]
    landing = {"schema": LANDING_SCHEMA, "id": time.strftime("%Y%m%d-%H%M%S") + "-" + uuid.uuid4().hex[:6], "kind": args.mode,
               "sessionId": args.session, "cwd": str(args.repo), "commit": commit, "base": args.base, "files": files[:400],
               "filesTotal": len(files), "recipes": wanted, "startedAt": time.strftime("%Y-%m-%dT%H:%M:%S%z")}
    done = record_landing(args.state, args.origin.rstrip("/"), landing)
    done.pop("recipes", None)
    landing_record(args.state, done).write_text(json.dumps(done, indent=1), encoding="utf-8")
    print(json.dumps({k: done[k] for k in ("id", "state", "wanted", "clips", "failed")}, indent=1))


if __name__ == "__main__":
    main()
