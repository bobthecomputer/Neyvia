"""Compile literal Neyvia shape lines for the optional, out-of-process Forma CLI."""

from __future__ import annotations

import hashlib
import json
import math
import os
from pathlib import Path
import re
import shutil
import subprocess
import tempfile
import time

from . import judge, normalize
from .gamedev import vocabulary


class Unsupported(ValueError):
    """The requested semantics need another provider."""


def binary():
    configured = os.environ.get("FORMA_BIN")
    path = configured or shutil.which("forma") or Path.home() / "Projects/forma-bin/forma.exe"
    return str(Path(path).resolve()) if Path(path).is_file() else None


def number(x):
    if type(x) not in (int, float) or not math.isfinite(x) or abs(x) > 1e7:
        raise ValueError("Expected a finite modelling coordinate")
    # Pipe interprets scientific notation differently across releases.
    return format(x, ".12f").rstrip("0").rstrip(".") or "0"


def vector(values, length=3):
    if not isinstance(values, (tuple, list)) or len(values) != length:
        raise ValueError(f"Expected {length} coordinates")
    return ",".join(number(x) for x in values)


def points(values, length):
    return "[" + ",".join("(" + vector(p, length) + ")" for p in values) + "]"


def ident(value):
    if not isinstance(value, str) or not re.fullmatch(r"[a-zA-Z_][a-zA-Z_0-9]{0,62}", value):
        raise Unsupported("Part names must be pipe identifiers")
    return value


def choice(value, options):
    if value not in options:
        raise Unsupported(f"Unsupported option {value!r}")
    return value


FIELDS = {
    "asset": "name",
    "primitive": "name kind scale location colour segments",
    "extrude": "name loops depth view colour",
    "tube": "name spine sections sides colour",
    "sweep": "name sections sides colour",
    "prism": "name loop axis depth colour",
    "lathe": "name profile sides colour",
    "pipe": "name outer inner height colour",
    "on": "target base",
    "align": "target axis side value",
    "bevel": "target edges width segments",
    "shade_smooth": "target",
    "material": "target slot colour metallic roughness",
    "reflect_copy": "target name axis",
    "mirror": "target axis keep",
    "move": "target by",
    "rotate": "target degrees",
    "subdivide": "target levels",
    "boolean": "target operand operation",
    "clearance": "a b",
    "section": "target z minWall",
}


def solid(op, a):
    if op == "asset":
        return 'load("input.glb")'
    if op == "primitive":
        expression = {
            "box": "box(2,2,2)",
            "sphere": "sphere(1)",
            "cylinder": "cyl(1,2)",
            "cone": "cone(1,0,2)",
        }.get(a["kind"])
        if "segments" in a:
            segs = int(choice(a["segments"], range(3, 97)))
            if a["kind"] == "cylinder":
                expression = f"cyl(1,2,segs={segs})"
            elif a["kind"] == "cone":
                expression = f"cone(1,0,2,segs={segs})"
            elif a["kind"] == "sphere" and segs != 32:
                raise Unsupported("Sphere tessellation requires Blender")
        if expression is None:
            raise Unsupported("Unsupported primitive")
        return (
            expression
            + " | scale("
            + vector(a.get("scale", [1] * 3))
            + ") | move("
            + vector(a.get("location", [0] * 3))
            + ")"
        )
    if op == "tube":
        section = a["sections"][0]
        if (
            any(sec != section for sec in a["sections"])
            or section[0] != section[1]
            or (len(section) > 2 and section[2] != 2)
        ):
            raise Unsupported("Variable or noncircular tube sections require Blender")
        if "sides" in a:
            raise Unsupported("Exact tube tessellation requires Blender")
        return "tube(" + points(a["spine"], 3) + ",r=" + number(section[0]) + ")"
    if op == "sweep":
        sides = int(choice(a.get("sides", 32), range(3, 129)))
        if not 2 <= len(a["sections"]) <= 256:
            raise ValueError("Sweep requires 2..256 sections")
        rings = []
        for section in a["sections"]:
            z, x, y, rx, ry = section[:5]
            power = section[5] if len(section) == 6 else 2
            if min(rx, ry) <= 0 or not 0.5 <= power <= 24:
                raise Unsupported("Degenerate sweep section needs Blender")
            ring = []
            for i in range(sides):
                c, t = math.cos(i * math.tau / sides), math.sin(i * math.tau / sides)
                ring.append(
                    [
                        x + rx * math.copysign(abs(c) ** (2 / power), c),
                        y + ry * math.copysign(abs(t) ** (2 / power), t),
                    ]
                )
            rings.append("(" + number(z) + "," + points(ring, 2) + ")")
        return "loft([" + ",".join(rings) + "])"
    if op == "prism":
        import numpy as np
        from scipy.spatial.transform import Rotation

        axis = np.asarray(a["axis"], float)
        axis /= np.linalg.norm(axis)
        basis = np.eye(3)[np.argmin(np.abs(axis))]
        u = np.cross(basis, axis)
        u /= np.linalg.norm(u)
        matrix = np.column_stack((u, np.cross(axis, u), axis))
        local = np.asarray(a["loop"], float) @ matrix
        if np.ptp(local[:, 2]) > 1e-7:
            raise Unsupported("A nonplanar prism requires Blender")
        depth = a.get("depth", 4)
        angles = Rotation.from_matrix(matrix).as_euler("xyz", degrees=True)
        return (
            "extrude2d("
            + points(local[:, :2].tolist(), 2)
            + ","
            + vector([local[0, 2].item() - depth, local[0, 2].item() + depth], 2)
            + ") | rot("
            + vector(angles.tolist())
            + ")"
        )
    if op == "lathe":
        sides = a.get("sides", 32)
        if type(sides) != int or not 3 <= sides <= 128:
            raise ValueError("lathe sides must be 3..128")
        return "revolve(" + points([[r, z] for z, r in a["profile"]], 2) + f",segs={sides})"
    if op == "pipe":
        return "pipe(" + vector([a["outer"], a["inner"], a["height"]]) + ")"
    loops = a["loops"]
    d = a["depth"] / 2
    holes = ",holes=[" + ",".join(points(loop, 2) for loop in loops[1:]) + "]" if len(loops) > 1 else ""
    expr = "extrude2d(" + points(loops[0], 2) + "," + vector([-d, d], 2) + holes + ")"
    rotation = {"front": "90,0,0", "side": "90,0,90", "back": "90,0,180", "top": "0,0,0"}
    return expr + " | rot(" + rotation[choice(a.get("view", "front"), rotation)] + ")"


def compile_program(program):
    if not isinstance(program, str) or len(program) > 500000:
        raise ValueError("Expected a literal shape program under 500 KB")
    parts, queries, profiles = {}, [], {}
    count = subdivisions = 0
    for line in program.splitlines():
        if not line.strip() or line.startswith(("CL ", "L ", "--")):
            continue
        m = re.fullmatch(r"shape\.([a-z_]+)\((\{.*\})\)", line.strip())
        if not m:
            raise ValueError("Expected shape.operation({JSON})")
        count += 1
        if count > 512:
            raise ValueError("Shape program exceeds 512 operations")
        op, a = m[1], json.loads(m[2])
        if op == "subdivide":
            subdivisions += a.get("levels", 1)
            if subdivisions > 3:
                raise ValueError("Subdivision budget exhausted")
        if op not in FIELDS or set(a) - set(FIELDS[op].split()):
            raise Unsupported(f"Unsupported operation or arguments for shape.{op}")
        if op in ("clearance", "section"):
            keys = ("a", "b") if op == "clearance" else ("target",)
            for k in keys:
                if ident(a[k]) not in parts:
                    raise ValueError("Unknown query part")
            queries.append((op, a))
            continue
        if op == "reflect_copy":
            name, src = ident(a["name"]), ident(a["target"])
            if name in parts or src not in parts:
                raise ValueError("Invalid reflection source or destination")
            axis = choice(a["axis"], ("x", "y", "z"))
            parts[name] = parts[src] + " | scale(" + vector([-1 if axis == j else 1 for j in "xyz"]) + ")"
            continue
        if "name" in a:
            name = ident(a["name"])
            if name in parts:
                raise ValueError("Duplicate part " + name)
            expr = solid(op, a)
            if "colour" in a:
                expr += " | color(" + vector(a["colour"]) + ")"
            parts[name] = expr
            if op == "pipe":
                profiles[name] = "annulus"
            continue
        name = ident(a["target"])
        if name not in parts:
            raise ValueError("Unknown target " + name)
        if op == "boolean":
            operand = ident(a["operand"])
            if operand == name or operand not in parts:
                raise ValueError("Expected a different existing operand")
            method = {"UNION": "add", "DIFFERENCE": "cut", "INTERSECT": "intersect"}[a["operation"]]
            # Pipe operators also have a function form. Compose the operand directly to consume it.
            expr = parts.pop(operand)
            arg = functional(expr)
            modifier = f"{method}({arg})"
        elif op == "on":
            base = ident(a["base"])
            if base not in parts or base == name:
                raise ValueError("Expected another existing base")
            modifier = "on(" + functional(parts[base]) + ")"
        elif op == "align":
            axis = choice(a["axis"], ("x", "y", "z"))
            side = choice(a["side"], ("min", "center", "max"))
            modifier = f"align({axis},{side},{number(a['value'])})"
        elif op == "bevel":
            edges = choice(
                a.get("edges", "sharp"), ("vertical", "top_rim", "bottom_rim", "outer_rim", "sharp", "all")
            )
            segs = choice(a.get("segments", 2), range(1, 9))
            modifier = f"bevel({edges},{number(a.get('width',.02))},{int(segs)})"
        elif op == "subdivide":
            modifier = f"subsurf(levels={int(choice(a.get('levels',1), (1,2)))})"
        elif op == "mirror":
            if "keep" not in a:
                raise Unsupported(
                    "Blender duplicates local mirrors; Forma mirror requires an explicit kept half"
                )
            axis = choice(a["axis"], ("x", "y", "z"))
            keep = choice(a["keep"], ("neg", "pos"))
            modifier = f'mirror({axis},keep="{keep}")'
        elif op == "shade_smooth":
            modifier = "smooth(angle=180)"
        elif op == "material":
            modifier = (
                'mat("'
                + ident(a["slot"])
                + '",color=('
                + vector(a["colour"])
                + "),metallic="
                + number(a.get("metallic", 0))
                + ",roughness="
                + number(a.get("roughness", 0.5))
                + ")"
            )
        elif op == "rotate":
            modifier = "rot(" + vector(a["degrees"]) + ")"
        else:
            modifier = "move(" + vector(a["by"]) + ")"
        parts[name] += " | " + modifier
        if op not in ("move", "align", "on", "material"):
            profiles.pop(name, None)
        if len(parts[name]) > 500000:
            raise ValueError("Expanded geometry exceeds 500 KB")
    if not 1 <= len(parts) <= 100 or len(queries) > 100:
        raise ValueError("Expected 1..100 parts and at most 100 queries")
    lines = [f"{name} = {expr}" for name, expr in parts.items()]
    for op, a in queries:
        keys = [a["a"], a["b"]] if op == "clearance" else [a["target"]]
        if any(k not in parts for k in keys):
            raise ValueError("Query refers to a consumed part")
        args = ",".join(keys) if op == "clearance" else keys[0] + "," + number(a["z"])
        lines.append(f"{op}({args})")
    return "\n".join(lines), parts, queries, profiles


def functional(expression):
    first, *rest = expression.split(" | ")
    for operation in rest:
        name, args = operation.split("(", 1)
        first = name + "(" + first + "," + args
    return first


def kernel(
    compiled,
    directory=None,
    render=False,
    *,
    camera=(38, 67),
    frame="view.png",
    export=True,
    asset=None,
    probes=False,
):
    pipe, parts, _, _ = compiled
    if directory:
        directory = Path(directory).resolve()
    exe = binary()
    if not exe:
        raise FileNotFoundError(
            "Forma is optional. Set FORMA_BIN to the forma CLI binary or add forma to PATH."
        )
    args = [exe, "eval", "--no-strict" if probes else "--strict", "--json"]
    if directory and export:
        args += ["--scene", "--out", str(directory / "model.glb")]
    if render:
        args += [
            "--render",
            str(directory / frame),
            "--camera",
            "ortho",
            "--yaw",
            str(camera[0]),
            "--pitch",
            str(camera[1]),
            "--size",
            "640",
            "--parts",
            ",".join(parts),
        ]
    needs_asset = 'load("input.glb")' in pipe
    if needs_asset != bool(asset):
        raise ValueError("shape.asset requires exactly one input GLB path in asset")
    with tempfile.TemporaryDirectory() as temp:
        if asset:
            from .forma_asset import checked_copy

            checked_copy(Path(asset), Path(temp) / "input.glb")
        result = subprocess.run(
            [*args, "-"],
            input=pipe,
            capture_output=True,
            encoding="utf-8",
            cwd=temp,
            timeout=45,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
    if result.returncode and not probes:
        raise ValueError("Forma rejected the candidate: " + (result.stderr or result.stdout)[-1200:])
    result = json.loads(result.stdout)
    if (not probes and not result.get("ok")) or set(result.get("parts", {})) != set(parts):
        raise ValueError("Incomplete Forma result")
    return result


def intersections(compiled, result, asset):
    pipe, expressions, queries, _ = compiled
    solids = result["parts"]
    names, probes, volumes = set(expressions), {}, {}
    for operation, query in queries:
        if operation != "clearance":
            continue
        pair = tuple(sorted([query["a"], query["b"]]))
        if pair in volumes or pair in probes:
            continue
        a, b = (solids[name] for name in pair)
        if any(
            min(a["bbox_max"][i], b["bbox_max"][i]) <= max(a["bbox_min"][i], b["bbox_min"][i])
            for i in range(3)
        ):
            volumes[pair] = 0.0
            continue
        label = "overlap"
        while label in names:
            label += "_"
        probes[pair] = label
        names.add(label)
        pipe += f"\n{label} = intersect({pair[0]},{pair[1]})"
    if probes:
        measured = kernel((pipe, names, [], {}), asset=asset, probes=True)["parts"]
        for pair, label in probes.items():
            solid = measured[label]
            volumes[pair] = solid["volume"] if solid["watertight"] or solid["verts"] == 0 else None
    return volumes


def observe(compiled, result, volumes=None):
    _, _, queries, profiles = compiled
    nodes = []

    def add(name, kind, facts):
        nodes.append({"id": name, "kind": kind, "measurements": facts})

    parts = result["parts"]
    groups = {}
    # A gap between bounding boxes proves separation. Treat overlapping boxes
    # as a single possible assembly when deciding whether it has floor support.
    for seed in parts:
        if seed in groups:
            continue
        members = {seed}
        queue = [seed]
        while queue:
            p = parts[queue.pop()]
            for name, q in parts.items():
                if name not in members and all(
                    p["bbox_min"][i] <= q["bbox_max"][i] + 1e-6
                    and q["bbox_min"][i] <= p["bbox_max"][i] + 1e-6
                    for i in range(3)
                ):
                    members.add(name)
                    queue.append(name)
        group = sorted(members)
        low_z = min(parts[n]["bbox_min"][2] for n in group)
        for name in members:
            groups[name] = (group, low_z)
    for name, p in parts.items():
        low, high = p["bbox_min"], p["bbox_max"]
        add(
            name,
            "solid",
            {
                "watertight": p["watertight"],
                "invalidSolid": not result["ok"],
                "nonManifold": p["non_manifold_edges"],
                "genus": p["genus"],
                "vertices": p["verts"],
                "faces": p["faces"],
                "triangles": p["tris"],
                "size": p["size"],
                "bounds": [low, high],
                "volume": p["volume"],
                "floorContact": low[2] <= 1e-6 and high[2] >= -1e-6,
                "isolatedAboveFloor": groups[name][1] > 1e-6,
                "groupFloorGap": max(0, groups[name][1]),
                "suspendedGroup": groups[name][0] if groups[name][1] > 1e-6 else [],
            },
        )
    answers = [s[7:] for s in result["text"].splitlines() if s.startswith("query: ")]
    if len(answers) != len(queries):
        raise ValueError("Forma returned incomplete query results")
    for i, ((op, a), answer) in enumerate(zip(queries, answers)):
        facts = {"query": answer, **a}
        if op == "clearance":
            volume = (volumes or {}).get(tuple(sorted([a["a"], a["b"]])))
            if volume is not None:
                facts.update(overlapVolume=volume, intersecting=volume > 0)
        elif "minWall" in a:
            # For concentric similar polygons, 2A/P is the normal wall thickness.
            # Forma prints rounded areas. Small sections below its precision stay unknown.
            m = re.search(r"loops=2 area=([\d.]+) perim=([\d.]+)", answer)
            if profiles.get(a["target"]) == "annulus" and m and float(m[2]) > 0.00005:
                upper = 2 * (float(m[1]) + 0.00005) / (float(m[2]) - 0.00005)
                facts.update(wallUpper=upper, thin=upper < float(number(a["minWall"])))
        add(f"{op}:{i}", op, facts)
    return nodes


def render_node(path, name="camera:view"):
    from PIL import Image, ImageChops

    with Image.open(path) as im:
        rgb = im.convert("RGB")
        box = ImageChops.difference(rgb, Image.new("RGB", rgb.size, rgb.getpixel((0, 0)))).getbbox()
        facts = {"empty": box is None, "contentBounds": list(box) if box is not None else None}
        if box:
            x0, y0, x1, y1 = box
            facts["touchesFrame"] = x0 == 0 or y0 == 0 or x1 == rgb.width or y1 == rgb.height
        return {"id": name, "kind": "render", "measurements": facts}


def evaluate(program, previous=None, directory=None, render=False, *, asset=None):
    started = time.perf_counter()
    compiled = compile_program(program)
    result = kernel(compiled, Path(directory).resolve() if directory else None, render, asset=asset)
    nodes = observe(compiled, result, intersections(compiled, result, asset))
    if render:
        nodes.append(render_node(directory / "view.png"))
    scene = normalize("forma", {"surface": "shape-program", "nodes": nodes})
    verdict = judge(scene, vocabulary("forma"), record=False)
    ancestor = compile_program(previous) if previous else None
    before = ancestor[1] if ancestor else {}
    after = compiled[1]
    changes = [("+" if k not in before else "~") + k for k in after if after[k] != before.get(k)] + [
        "-" + k for k in before if k not in after
    ]
    lines = ["S forma [part WT NM genus size floor volume]"]
    for node in nodes:
        p = node["measurements"]
        if node["kind"] == "solid":
            lines.append(
                f"E {node['id']} {p['watertight']} {p['nonManifold']} {p['genus']} {p['size']} {p['floorContact']} {p['volume']:.6g}"
            )
        elif "query" in p:
            detail = ""
            if "overlapVolume" in p:
                detail = f" overlap_volume={p['overlapVolume']:.6g} intersecting={p['intersecting']}"
            elif "wallUpper" in p:
                detail = f" wall_upper={p['wallUpper']:.6g} thin={p['thin']}"
            lines.append("E " + p["query"] + detail)
    deltas = {}
    if ancestor and any(tag.startswith("~") for tag in changes):
        measured = kernel(ancestor, asset=asset)["parts"]
        for tag in changes:
            if not tag.startswith("~"):
                continue
            name = tag[1:]
            old, new = measured[name], result["parts"][name]
            deltas[name] = {
                k: {"from": old[k], "to": new[k]}
                for k in ("size", "bbox_min", "volume", "genus", "watertight")
                if old[k] != new[k]
            }
    lines.append("D " + (" ".join(changes) or "unchanged"))
    for name, delta in deltas.items():
        if delta:
            lines.append("D " + name + " " + json.dumps(delta, separators=(",", ":")))
    if previous is None:
        lines.append("D kernel " + result["diff"])
    for f in verdict["findings"]:
        lines.append("X " + f["predicate"] + " " + f["node"])
    return {
        "ok": True,
        "route": "forma",
        "cl": "\n".join(lines),
        "kernelMs": result["elapsed_ms"],
        "elapsedMs": round(1000 * (time.perf_counter() - started), 2),
        "changes": changes,
        "deltas": deltas,
        "nodes": nodes,
        "findings": verdict["findings"],
        "warnings": result["warnings"],
    }


def build(program, out, *, render=False, previous=None, asset=None):
    """Publish a complete new build folder. Failure never replaces a prior build."""
    out = Path(out).resolve()
    if out.exists():
        raise ValueError("Choose a new output directory")
    out.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=out.parent) as temp:
        stage = Path(temp) / "build"
        stage.mkdir()
        result = evaluate(program, previous, stage, render, asset=asset)
        files = ["model.glb"] + (["view.png"] if render else [])
        result.update(
            out=str(out), files={k: hashlib.sha256((stage / k).read_bytes()).hexdigest() for k in files}
        )
        (stage / "model.cl").write_text(program, encoding="utf-8")
        (stage / "receipt.json").write_text(json.dumps(result, indent=2), encoding="utf-8")
        stage.rename(out)
    return result
