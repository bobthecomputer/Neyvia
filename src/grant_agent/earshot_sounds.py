"""Make sounds with Earshot 1.0: from words, from a design, from a cookbook recipe, or built from recorded parts.

Four tools next to the ears tools (sfx_review routes every ``ears.*`` name here when it is one of these):

- ``ears.make``: a sound from a request in words (or a design id, or a cookbook recipe), written to a file;
- ``ears.build``: a sound the catalogue lacks, built from its recorded parts; writes the sound and its recipe;
- ``ears.designs``: the designs Earshot can make (922 in 1.0), searched the way make ranks them;
- ``ears.recipes``: the cookbook (recipes built from the catalogue's parts), or one recipe.

Earshot runs in its own venv (earshot_home finds it from a checkout or a sealed release), offline, CPU, no model
download. Every written sound is then listened to by Neyvia's own ears.check (measured, no model), so a made sound is
never called done unheard: the result carries ``listened`` and the ears summary next to Earshot's own verdict.
"""
from __future__ import annotations

import glob
import json
import re
import subprocess
import time
from pathlib import Path

from .plain_names import plain_name

NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)
AUDIO = (".wav", ".flac", ".ogg", ".mp3", ".m4a", ".webm")
NAMES = ("ears.make", "ears.build", "ears.designs", "ears.recipes")
READ = {"ears.designs", "ears.recipes"}

TEXT = {"type": "string"}
DEFINITIONS = [
    ("ears.make", "Make a sound effect from words with Earshot 1.0 (or from a design id or a cookbook recipe), write it to a "
                  "file and listen to it before returning. No model, no network; about 20 s.",
     {"want": TEXT, "out": TEXT, "sound": TEXT, "recipe": TEXT, "seed": {"type": "integer", "minimum": 0},
      "dur": {"type": "number", "minimum": 0.05, "maximum": 120}, "use": {"type": "string", "enum": ["interface", "game", "film"]},
      "again": {"type": "boolean"}}, []),
    ("ears.build", "Build a sound the catalogue lacks from Earshot's recorded parts, named in words (\"hail on a tin roof\"); "
                   "writes the sound and its recipe beside it, then listens to it. listen=true lets Earshot hear and tune it "
                   "(loads its listening models, slower).",
     {"want": TEXT, "out": TEXT, "parts": {"type": "array", "items": TEXT, "maxItems": 8},
      "without": {"type": "array", "items": TEXT, "maxItems": 16}, "rounds": {"type": "integer", "minimum": 0, "maximum": 40},
      "listen": {"type": "boolean"}, "seed": {"type": "integer", "minimum": 0},
      "use": {"type": "string", "enum": ["interface", "game", "film"]}, "again": {"type": "boolean"}}, ["want"]),
    ("ears.designs", "List the sound designs Earshot can make (922 in 1.0), ranked for words the way make ranks them; "
                     "filter by domain (ui, game, motion, ambience, music), kind or family.",
     {"search": TEXT, "domain": {"type": "string", "enum": ["ui", "game", "motion", "ambience", "music"]}, "kind": TEXT,
      "family": TEXT, "limit": {"type": "integer", "minimum": 1, "maximum": 200}}, []),
    ("ears.recipes", "List Earshot's cookbook (recipes that build sounds from the catalogue's parts), or show one recipe by name.",
     {"name": TEXT}, []),
]


class EarshotError(RuntimeError):
    pass


def _install(root):
    from .earshot_home import find, how_to_add, missing_text
    install = find(root)
    if install is None:
        raise EarshotError(missing_text(root))
    if install["version"] != "1.0":
        raise EarshotError("Making sounds needs Earshot 1.0, and only the older 0.2 is installed. "
                           + how_to_add() + " The older one stays.")
    return install


def run_earshot(root, args, *, timeout=600):
    """Run one Earshot 1.0 command with --json in its own venv; returns its JSON result."""
    from .earshot_home import environment
    install = _install(root)
    done = subprocess.run([install["python"], "-X", "utf8", "-I", "-m", "earshot", *args, "--json"], capture_output=True, text=True,
                          encoding="utf-8", errors="replace", timeout=timeout, env=environment(install, threads=3),
                          creationflags=NO_WINDOW, stdin=subprocess.DEVNULL)
    try:
        out = json.loads(done.stdout)
    except json.JSONDecodeError:
        tail = (done.stderr or done.stdout).strip().splitlines()
        raise EarshotError(f"earshot {args[0]} stopped (exit {done.returncode}): " + (tail[-1] if tail else "no output"))
    if done.returncode and isinstance(out, dict) and out.get("error"):
        raise EarshotError(f"earshot {args[0]}: {out['error']}")
    return out


def _slug(text):
    return plain_name(text or "sound", lambda name: re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")[:48], fallback="sound", limit=48)


def _out(base, value, want, guard=None):
    """The file to write: inside the workspace (guard), with an audio extension; a default under outputs/sounds."""
    path = Path(value).expanduser() if value else Path("outputs/sounds") / (_slug(want) + "-" + time.strftime("%H%M%S") + ".wav")
    path = (base / path).resolve() if not path.is_absolute() else path.resolve()
    if path.suffix.lower() not in AUDIO:
        raise ValueError("out must end in " + ", ".join(AUDIO))
    if guard is not None:
        path = Path(guard(base, str(path)))
    path.parent.mkdir(parents=True, exist_ok=True)
    return path


def _listen(path, use):
    from .sfx_review import check
    report = check(str(path), use=use or "game")
    return {"listened": report["listened"], "ok": report["ok"], "summary": report["summary"],
            "findings": len(report["findings"]), "cl": report["cl"][:4000], "card": report["card"]}


def make(root, base, args, guard=None):
    if not (args.get("want") or args.get("sound") or args.get("recipe")):
        raise ValueError("Say the sound in words (want), or name a design (sound) or a cookbook recipe (recipe)")
    made_key = _made_key(root, base, "make", args)
    if found := _already(root, base, made_key, args):
        return found
    out = _out(base, args.get("out"), args.get("want") or args.get("sound") or args.get("recipe"), guard)
    command = ["make"] + ([args["want"]] if args.get("want") else []) + ["-o", str(out)]
    for key in ("sound", "recipe", "seed", "dur"):
        if args.get(key) is not None:
            command += ["--" + key, str(args[key])]
    began = time.perf_counter()
    from .kept_files import around
    made = around([(out.parent, glob.escape(out.stem) + ".*")], lambda: run_earshot(root, command, timeout=600))
    if not out.is_file():
        raise EarshotError("Earshot answered but wrote no file at " + str(out))
    ears = _listen(out, args.get("use"))
    _remember_made(root, made_key, out)
    return {"ok": ears["ok"], "path": str(out), "sound": made.get("sound"), "summary": made.get("summary"),
            "why": made.get("why"), "also": made.get("also"), "takes": made.get("takes"), "listened": ears["listened"],
            "ears": ears, "earshot": "1.0", "seconds": round(time.perf_counter() - began, 2), **_kept(made)}


def _made_key(root, base, name, args):
    """The same request for the same file: what a second making of a finished sound would repeat."""
    from .situation_lessons import signature
    asked = {key: args[key] for key in ("want", "sound", "recipe", "seed", "dur", "parts", "without", "use", "rounds", "listen", "out") if args.get(key) is not None}
    return signature(str(base), name, asked)


def _remember_made(root, key, out):
    from .situation_lessons import made
    made(root, key, out)


def _already(root, base, key, args):
    """The finished file to hand back, when a lesson says not to make it twice. again=true makes a new one."""
    from .situation_lessons import made_again
    found = made_again(root, base, key, again=bool(args.get("again")))
    if not found:
        return None
    ears = _listen(Path(found["path"]), args.get("use"))
    return {"ok": ears["ok"], "path": found["path"], "reused": True, "listened": ears["listened"], "ears": ears, "earshot": "1.0",
            "summary": "Already made, so it was not made again. Pass again=true for a new take.", "lesson": found["lesson"], "seconds": 0}


def _kept(answer):
    return {key: answer[key] for key in ("keptFiles", "keptNote") if key in answer}


def build(root, base, args, guard=None):
    want = (args.get("want") or "").strip()
    if not want:
        raise ValueError("Say the sound to build in words (want)")
    made_key = _made_key(root, base, "build", args)
    if found := _already(root, base, made_key, args):
        return found
    out = _out(base, args.get("out"), want, guard)
    command = ["build", want, "-o", str(out), "--rounds", str(int(args.get("rounds", 0)))]
    for part in args.get("parts") or []:
        command += ["--part", str(part)]
    if args.get("without"):
        command += ["--without", *map(str, args["without"])]
    if args.get("seed") is not None:
        command += ["--seed", str(args["seed"])]
    if not args.get("listen"):
        command.append("--no-listen")
    began = time.perf_counter()
    from .kept_files import around
    built = around([(out.parent, glob.escape(out.stem) + ".*")],
                   lambda: run_earshot(root, command, timeout=1800 if args.get("listen") else 600))
    if not out.is_file():
        raise EarshotError("Earshot answered but wrote no file at " + str(out))
    recipe = built.get("recipe_file")
    ears = _listen(out, args.get("use"))
    _remember_made(root, made_key, out)
    heard = built.get("heard") or {}
    return {"ok": ears["ok"], "path": str(out), "recipePath": recipe if recipe and Path(recipe).is_file() else None,
            "recipe": built.get("recipe"), "sound": built.get("sound"), "summary": built.get("summary"),
            "earshotClean": heard.get("clean"), "earshotHeard": bool(args.get("listen")), "tuned": built.get("tuned"),
            "listened": ears["listened"], "ears": ears, "earshot": "1.0", "seconds": round(time.perf_counter() - began, 2), **_kept(built)}


def designs(root, args):
    command = ["sounds"]
    for key in ("search", "domain", "kind", "family"):
        if args.get(key):
            command += ["--" + key, str(args[key])]
    found = run_earshot(root, command, timeout=180)
    rows = found.get("sounds") or []
    limit = int(args.get("limit") or 20)
    keep = ("id", "kind", "says", "uses", "domains", "dur_s", "loop")
    first = (found.get("summary") or "").splitlines()
    return {"ok": True, "count": len(rows), "shown": min(limit, len(rows)), "summary": first[0] if first else "",
            "designs": [{k: row.get(k) for k in keep} for row in rows[:limit]], "earshot": "1.0"}


def recipes(root, args):
    if args.get("name"):
        found = run_earshot(root, ["recipe", str(args["name"])], timeout=120)
        return {"ok": True, "name": args["name"], "recipe": found, "earshot": "1.0"}
    found = run_earshot(root, ["recipe", "--list"], timeout=120)
    rows = found.get("recipes") or []
    names = [r if isinstance(r, str) else r.get("name") for r in rows]
    first = (found.get("summary") or "").splitlines()
    return {"ok": True, "count": len(names), "summary": first[0] if first else "", "recipes": names, "earshot": "1.0"}


def call(service, name, args):
    root = Path(service.bus.root) if service is not None and hasattr(service, "bus") else None
    base = root or Path.cwd()
    guard = None
    if service is not None and hasattr(service, "bus"):
        from .neyvia_files_tools import guard
    try:
        if name == "ears.make":
            return make(root, base, args, guard)
        if name == "ears.build":
            return build(root, base, args, guard)
        if name == "ears.designs":
            return designs(root, args)
        if name == "ears.recipes":
            return recipes(root, args)
    except (EarshotError, subprocess.TimeoutExpired) as exc:
        return {"ok": False, "listened": False, "error": str(exc)}
    raise ValueError("Unknown Earshot tool: " + name)
