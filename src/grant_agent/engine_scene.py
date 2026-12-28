"""Literal, Y-up scene programs shared by the two engine writers."""

from __future__ import annotations

import hashlib
import json
import math
import re
import os
import shutil
import subprocess
from functools import lru_cache
import sys
import tempfile
import time
from itertools import combinations
from pathlib import Path
from xml.etree import ElementTree as ET

from . import roblox_studio as rb
from . import scene_unity as unity
from .subprocess_utils import hidden_windows_subprocess_kwargs

TEXT = {"type": "string"}
DEFINITIONS = []
MUTABILITY = {}
for engine in ("roblox", "unity"):
    for action in ("eval", "build"):
        name = f"{engine}.scene_{action}"
        fields = {"program": TEXT, "previous": TEXT}
        if action == "build":
            fields.update(out=TEXT, render={"type": "boolean"})
        DEFINITIONS.append(
            (
                name,
                (f"Build a new {engine} scene from a complete scene CL program (Neyvia's own literal, Y-up scene "
                 "language), not from an existing place, Rojo project or model.json: it writes a fresh "
                 + (".rbxlx place" if engine == "roblox" else "Unity scene") + " in a new directory. render=true draws "
                 "that program through the shared Forma and LAYA path (not the engine), so it cannot show an existing "
                 "game; use roblox.studio_test for real engine frames. previous= returns a JSON Patch against it."
                 if action == "build" else
                 f"Evaluate a complete {engine} scene CL program (Neyvia's own literal, Y-up scene language, not an "
                 "existing place): checks and measurements without writing anything. previous= returns a JSON Patch "
                 "against it."),
                fields,
                ["program"] + (["out"] if action == "build" else []),
            )
        )
        MUTABILITY[name] = "read" if action == "eval" else "artifact_write"


def vector(word, length=3):
    values = [float(t) for t in word.split(",")]
    if len(values) != length or any(
        not math.isfinite(v) or abs(v) > 100000 for v in values
    ):
        raise ValueError(f"expected {length} finite coordinates within 100000")
    return values


def handle(word):
    if not re.fullmatch(r"[A-Za-z][A-Za-z0-9_]{0,47}", word) or re.fullmatch(
        r"CON|PRN|AUX|NUL|COM[1-9]|LPT[1-9]", word, re.I
    ):
        raise ValueError("invalid handle " + word)
    return word


def parse(program, engine):
    nodes, scripts = {}, {}
    if (
        not isinstance(program, str)
        or len(program) > 200000
        or len(program.splitlines()) > 512
    ):
        raise ValueError("scene budget is 512 lines and 200000 characters")
    for line, raw in enumerate(program.splitlines(), 1):
        words = raw.split()
        if not words or words[0].startswith("#"):
            continue
        try:
            op, key, *args = words
            handle(key)
            if op in ("box", "sphere", "mesh", "copy"):
                if key.lower() in {k.lower() for k in nodes} or len(nodes) >= 100:
                    raise ValueError("duplicate handle or 100 part budget exceeded")
                if op == "copy":
                    source, position = args
                    nodes[key] = dict(nodes[source], position=vector(position))
                    continue
                position, size, *extra = args
                node = dict(
                    kind=op,
                    position=vector(position),
                    size=vector(size),
                    collide=True,
                    colour="a3a2a5",
                )
                if min(node["size"]) < 0.001:
                    raise ValueError("size must be at least .001 on each axis")
                if op == "mesh":
                    if engine != "unity" or not 3 <= len(extra) <= 32:
                        raise ValueError(
                            "Unity mesh needs 3..32 convex footprint vertices"
                        )
                    loop = [vector(p, 2) for p in extra]
                    if any(
                        min(p[i] for p in loop) != -0.5
                        or max(p[i] for p in loop) != 0.5
                        for i in (0, 1)
                    ):
                        raise ValueError("mesh footprint spans -.5..+.5 on both axes")
                    for i, a in enumerate(loop):
                        b = loop[(i + 1) % len(loop)]
                        if any(
                            (b[0] - a[0]) * (c[1] - a[1])
                            - (b[1] - a[1]) * (c[0] - a[0])
                            <= 0
                            for j, c in enumerate(loop)
                            if j not in (i, (i + 1) % len(loop))
                        ):
                            raise ValueError(
                                "mesh footprint must be strictly convex and counterclockwise"
                            )
                    node["loop"] = loop
                elif extra:
                    raise ValueError("unexpected primitive arguments")
                nodes[key] = node
                continue
            node = nodes[key]
            if op == "yaw":
                (degrees,) = args
                node["yaw"] = vector(degrees, 1)[0] % 360
            elif op == "on":
                (base,) = args
                if base == key:
                    raise ValueError("cannot place a part on itself")
                ref = nodes[base]
                node["position"] = list(ref["position"])
                node["position"][1] += (ref["size"][1] + node["size"][1]) / 2
            elif op == "align":
                base, axis = args
                index = ["x", "y", "z"].index(axis)
                node["position"][index] = nodes[base]["position"][index]
            elif op == "grid":
                (step,) = vector(args[0], 1)
                if len(args) != 1 or step < 0.0001:
                    raise ValueError("grid spacing must be at least .0001")
                node["position"] = [round(v / step) * step for v in node["position"]]
            elif (
                op == "colour"
                and len(args) == 1
                and re.fullmatch("[0-9A-Fa-f]{6}", args[0])
            ):
                node["colour"] = args[0].lower()
            elif op == "collision" and args in (["on"], ["off"]):
                node["collide"] = args[0] == "on"
            elif op == "script":
                _, _, cls, source = raw.strip().split(None, 3)
                handle(cls)
                if cls.casefold() in {s.casefold() for s in scripts}:
                    raise ValueError("duplicate script name")
                source = json.loads(source)
                if not isinstance(source, str) or not source.strip():
                    raise ValueError("script expects a JSON source string")
                scripts[cls] = {"target": key, "source": source}
            else:
                raise ValueError("unknown operation or arguments")
        except (ValueError, KeyError, IndexError, OverflowError) as err:
            reason = str(err)
            if "values to unpack" in reason or isinstance(err, IndexError):
                # A Python unpack message told the caller nothing (8 Dec: program "help" answered
                # "not enough values to unpack (expected at least 2, got 1)").
                reason = (f"{raw.strip()!r} is not a scene line. Each line is OP NAME ARGS: box|sphere NAME X,Y,Z W,H,D; "
                          "copy NAME SOURCE X,Y,Z; then yaw, on, align, grid, colour RRGGBB, collision on|off or "
                          "script CLASS \"source\" on an existing NAME; # starts a comment")
            raise ValueError(f"line {line}: {reason}") from err
    if not nodes:
        raise ValueError("scene is empty")
    return {"parts": nodes, "scripts": scripts}


def patch(before, after, path=""):
    ops = []
    for key in sorted(before.keys() | after.keys()):
        dest = path + "/" + key
        if key not in after:
            ops.append(dict(op="remove", path=dest))
        elif key not in before:
            ops.append(dict(op="add", path=dest, value=after[key]))
        elif isinstance(before[key], dict) and isinstance(after[key], dict):
            ops.extend(patch(before[key], after[key], dest))
        elif before[key] != after[key]:
            ops.append(dict(op="replace", path=dest, value=after[key]))
    return ops


def roblox(scene):
    place = rb.Place(ET.ElementTree(ET.fromstring(rb.TEMPLATE)))
    level = rb.new_item(place, "Model", "Level")
    place.ensure("Workspace").append(level)
    place.ensure("ServerScriptService").append(
        rb.new_script(place, "Script", "NeyviaPlaytest", rb.PLAYTEST_SOURCE)
    )
    items = {}
    for key, n in scene["parts"].items():
        rgb = tuple(bytes.fromhex(n["colour"]))
        item = rb.new_part(
            place,
            key,
            n["position"],
            n["size"],
            cls="SpawnLocation" if key == "Spawn" else "Part",
            color=rgb,
        )
        if n["kind"] == "sphere":
            rb.put(item, "shape", 0, "token")
        if n.get("yaw"):
            frame = rb.prop(item, "CFrame")
            angle = math.radians(n["yaw"])
            c, s = math.cos(angle), math.sin(angle)
            for axis, value in (("R00", c), ("R02", s), ("R20", -s), ("R22", c)):
                frame.find(axis).text = format(value, ".12g")
        rb.put(item, "CanCollide", n["collide"])
        level.append(item)
        items[key] = item
    for name, s in scene["scripts"].items():
        items[s["target"]].append(rb.new_script(place, "Script", name, s["source"]))
    return place


def analyse(scene, engine):
    parts = scene["parts"]
    issues = []
    if "Spawn" not in parts or not parts["Spawn"]["collide"]:
        issues.append("missing collidable Spawn")
    support = set()
    edges = {k: set() for k in parts}
    extents = {}
    for key, part in parts.items():
        w, h, d = part["size"]
        angle = math.radians(part.get("yaw", 0))
        c, s = abs(math.cos(angle)), abs(math.sin(angle))
        extents[key] = [w * c + d * s, h, w * s + d * c]
    for (a, n), (b, m) in combinations(parts.items(), 2):
        delta = [
            abs(x - y) - (s + t) / 2
            for x, y, s, t in zip(n["position"], m["position"], extents[a], extents[b])
        ]
        if not (n["collide"] and m["collide"]):
            continue
        if max(delta) < -1e-6:
            issues.append(f"bounds overlap {a} {b}")
        if max(delta[0], delta[2]) < 0 and abs(delta[1]) < 1e-6:
            support.add(a if n["position"][1] > m["position"][1] else b)
        rise = m["position"][1] - n["position"][1] + (m["size"][1] - n["size"][1]) / 2
        if math.hypot(max(0, delta[0]), max(0, delta[2])) <= 2:
            if rise <= 1.5:
                edges[a].add(b)
            if -rise <= 1.5:
                edges[b].add(a)
    for k, n in parts.items():
        # Roblox parts are written anchored, so a platform in the air is level design; reach still catches the ones
        # nobody can get to.
        if (
            engine != "roblox"
            and n["collide"]
            and n["position"][1] - n["size"][1] / 2 > 1e-6
            and k not in support
        ):
            issues.append("floating " + k)
    if engine == "roblox":
        reach = rb.reach(roblox(scene))
        issues.extend(
            "unreachable " + path.rsplit("/", 1)[-1] for path in reach["unreachable"]
        )
    else:
        visited, todo = set(), (
            ["Spawn"] if "Spawn" in parts and parts["Spawn"]["collide"] else []
        )
        while todo:
            k = todo.pop()
            if k not in visited:
                visited.add(k)
                todo.extend(edges[k] - visited)
        issues.extend(
            "unreachable " + k
            for k, n in parts.items()
            if n["collide"] and k not in visited
        )
    return issues


def render(scene, engine, out):
    lines = []
    unit = 0.28 if engine == "roblox" else 1
    for name, n in scene["parts"].items():
        x, y, z = [v * unit for v in n["position"]]
        w, h, d = [v * unit for v in n["size"]]
        colour = [v / 255 for v in bytes.fromhex(n["colour"])]
        if n["kind"] == "mesh":
            loop = [[u * w, -v * d] for u, v in reversed(n["loop"])]
            params = dict(name=name, loops=[loop], depth=h, view="top", colour=colour)
            lines.append("shape.extrude(" + json.dumps(params) + ")")

        else:
            params = dict(
                name=name,
                kind=n["kind"],
                location=[0, 0, 0] if n.get("yaw") else [x, -z, y],
                scale=[w / 2, d / 2, h / 2],
                colour=colour,
            )
            lines.append("shape.primitive(" + json.dumps(params) + ")")
        if n.get("yaw"):
            lines.append(
                "shape.rotate("
                + json.dumps(dict(target=name, degrees=[0, 0, n["yaw"]]))
                + ")"
            )
        if n.get("yaw") or n["kind"] == "mesh":
            lines.append(
                "shape.move(" + json.dumps(dict(target=name, by=[x, -z, y])) + ")"
            )
    program = "\n".join(lines)
    try:
        from .scene_core import forma
    except ImportError:
        # Separate Plan 48 worktrees can use the model provider before integration.
        provider = Path(
            os.environ.get("NEYVIA_FORMA_SOURCE")
            or Path(__file__).resolve().parents[3] / "model" / "src"
        )
        if not (provider / "grant_agent/scene_core/forma.py").is_file():
            raise ValueError(
                "Install the Plan 48 Forma module or set NEYVIA_FORMA_SOURCE to its src folder"
            )
        runner = (
            "import sys,json;from grant_agent.scene_core import forma;"
            "print(json.dumps(forma.build(sys.stdin.read(),sys.argv[1],render=True)))"
        )
        proc = subprocess.run(
            [sys.executable, "-c", runner, str(out)],
            input=program,
            cwd=provider,
            env={**os.environ, "PYTHONPATH": str(provider)},
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="console",
            timeout=60,
            **hidden_windows_subprocess_kwargs(),
        )
        if proc.returncode:
            raise ValueError("Forma: " + proc.stderr.strip()[-1000:])
        return json.loads(proc.stdout)
    return forma.build(program, out, render=True)


def call(service, name, args):
    started = time.perf_counter()
    engine, action = name.split(".")
    try:
        scene = parse(args["program"], engine)
        previous = (
            parse(args["previous"], engine)
            if args.get("previous")
            else {"parts": {}, "scripts": {}}
        )
        findings = analyse(scene, engine)
        scripts = scene["scripts"]
        compiler = (
            unity.check_scripts(scripts) if engine == "unity" else check_luau(scripts)
        )
        response = dict(
            ok=compiler["ok"] and not findings,
            findings=findings,
            compiler=compiler,
            counts={k: len(v) for k, v in scene.items()},
            patch=patch(previous, scene),
        )
        response["cl"] = (
            "S "
            + engine
            + " [parts scripts]\nE scene "
            + str(len(scene["parts"]))
            + " "
            + str(len(scripts))
        )
        for delta in response["patch"]:
            response["cl"] += "\nD " + json.dumps(delta, separators=(",", ":"))
        for issue in findings:
            response["cl"] += "\nX " + issue
        if not response["ok"]:
            response["error"] = "; ".join(
                findings
                or compiler.get("errors", [])
                or [
                    compiler.get("diagnostics")
                    or compiler.get("error", "script check failed")
                ]
            )[:1000]
        if response["ok"] and action == "scene_build":
            from .neyvia_gamedev import asking, project_path
            out = asking(
                service, lambda: project_path(service.bus.root, args["out"], new=True)
            )
            if isinstance(out, dict):
                return out  # the person is asked first
            if out.exists():
                raise ValueError("choose a new output directory")
            out.parent.mkdir(parents=True, exist_ok=True)
            with tempfile.TemporaryDirectory(dir=out.parent) as tmp:
                stage = Path(tmp) / "candidate"
                stage.mkdir()
                if engine == "unity":
                    unity.write(scene, stage)
                    main = "Assets/Scenes/Main.unity"
                else:
                    place = roblox(scene)
                    main = "place.rbxlx"
                    place.save(stage / main)
                    rb.export_model(
                        stage / main, "Workspace/Level", stage / "Level.rbxmx"
                    )
                if args.get("render"):
                    verdict = render(scene, engine, stage / "preview")
                    response.update(
                        preview=str(out / "preview/view.png"), laya=verdict["findings"]
                    )
                (stage / "scene.cl").write_text(args["program"], encoding="utf-8")
                response.update(
                    scene=str(out / main),
                    sha256=hashlib.sha256((stage / main).read_bytes()).hexdigest(),
                )
                stage.rename(out)
        response["elapsedMs"] = round((time.perf_counter() - started) * 1000, 2)
        return response
    except (
        ValueError,
        OSError,
        ImportError,
        RuntimeError,
        subprocess.TimeoutExpired,
    ) as err:
        return {
            "ok": False,
            "error": str(err),
            "elapsedMs": round((time.perf_counter() - started) * 1000, 2),
        }


def check_luau(scripts):
    if not scripts:
        return {"ok": True, "scripts": 0}
    analyzer = os.environ.get("LUAU_ANALYZE") or shutil.which("luau-analyze")
    if not analyzer or not Path(analyzer).is_file():
        return {
            "ok": False,
            "error": "Script checks require luau-analyze on PATH or LUAU_ANALYZE",
        }
    sources = tuple(
        sorted((name, script["source"]) for name, script in scripts.items())
    )
    return dict(
        _luau_compile(
            str(Path(analyzer).resolve()), Path(analyzer).stat().st_mtime_ns, sources
        )
    )


@lru_cache(maxsize=32)
def _luau_compile(exe, version, sources):
    globals_ = "game workspace script task Instance Enum CFrame Vector2 Vector3 Color3 UDim UDim2 BrickColor RaycastParams Random typeof warn shared".split()
    with tempfile.TemporaryDirectory() as tmp:
        folder = Path(tmp)
        (folder / ".luaurc").write_text(
            json.dumps({"globals": globals_}), encoding="utf-8"
        )
        files = []
        errors = []
        for name, source in sources:
            files.append(name + ".luau")
            (folder / files[-1]).write_text(source, encoding="utf-8")
            # Leave Luau syntax to the compiler, including if-expressions.
            errors.extend(
                f"{name}:{d['line']} {d['text']}"
                for d in rb.check_luau(source, name)["findings"]
                if d["level"] == "error" and d["rule"] not in ("block", "brackets")
            )
        rc = subprocess.run(
            [exe, "--mode=strict", *files],
            cwd=folder,
            capture_output=True,
            timeout=30,
            **hidden_windows_subprocess_kwargs(),
        )
        diagnostics = (rc.stdout + rc.stderr).decode(errors="replace").strip()
        if rc.returncode:
            errors.append(diagnostics[:4000] or f"luau-analyze exit {rc.returncode}")
        return {
            "ok": not errors,
            "tool": "luau-analyze",
            "exit": rc.returncode,
            "errors": errors,
            "diagnostics": diagnostics[:4000],
        }
