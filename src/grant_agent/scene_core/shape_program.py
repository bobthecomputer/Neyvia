"""LAYA for shape programs: a 3D asset from words through our own code, with no model call in the loop.

A shape program (neyvia_image_studio.PROGRAM_SCHEMA: primitives with full extents, location, rotation, colour,
mirror and cut) is what Neyvia's Blender builder turns into a GLB. Words become a program once (the caller's own
design, one text-model design call, or the local template); after that LAYA measures facts on the program itself and
applies one reversible edit at a time, keeping it only when the findings strictly shrink:

  island     parts that touch nothing else (a floating handle, a crown hovering over the trunk)
  sliver     a part thinner than 4 mm on some axis (invisible in game, z-fighting)
  size       the whole asset outside 5 cm-50 m (a "sword" 400 m long, a "house" 2 cm high)
  dead_cut   a cut part that misses the part it should carve
  mirror_on_plane  a mirrored part sitting on its own mirror plane (doubles faces in place)
  duplicate  two identical parts in the same place

Then Blender builds once (neyvia_image_studio.run_blender: GLB, OBJ, preview, four views, mesh statistics).
Receipt: neyvia.laya3d-model/1 with every step, kept or reverted, and the findings before and after.
"""
from __future__ import annotations

import copy
import itertools
import json
import math
import time
from pathlib import Path

EPS = 0.004          # touching tolerance, metres
SLIVER = 0.004       # thinnest visible extent, metres
SIZE_RANGE = (0.05, 50.0)   # flags only absurd scale (a 2 cm house, a 400 m sword)


def _extents(part):
    size = [abs(float(v)) for v in part["size"]]
    if part["primitive"] == "torus":
        size = [size[0], size[0], size[2]]   # outer diameter in x/y, tube thickness in z
    return size


def box(part, flip=None):
    """World axis-aligned box of a part (rotation applied to its corners); flip mirrors it across x=0 or y=0."""
    sx, sy, sz = (v / 2 for v in _extents(part))
    loc = [float(v) for v in part["location"]]
    # |R| times the local half-extents gives the same bounds as rotating all
    # eight corners. The common unrotated case needs no trig or point lists.
    angles = part.get("rotation") or (0, 0, 0)
    if any(angles):
        a, b, c = map(math.radians, map(float, angles))
        ca, cb, cc = math.cos(a), math.cos(b), math.cos(c)
        sa, sb, sc = math.sin(a), math.sin(b), math.sin(c)
        sx, sy, sz = (
            abs(cc*cb)*sx + abs(cc*sb*sa-sc*ca)*sy + abs(cc*sb*ca+sc*sa)*sz,
            abs(sc*cb)*sx + abs(sc*sb*sa+cc*ca)*sy + abs(sc*sb*ca-cc*sa)*sz,
            abs(sb)*sx + abs(cb*sa)*sy + abs(cb*ca)*sz,
        )
    if flip in ("x", "y"):
        axis = 0 if flip == "x" else 1
        loc[axis] = -loc[axis]
    x, y, z = loc
    return [x-sx, y-sy, z-sz], [x+sx, y+sy, z+sz]


def _touch(a, b, eps=EPS):
    return all(a[0][i] <= b[1][i] + eps and b[0][i] <= a[1][i] + eps for i in range(3))


def _solids(program):
    """(index, box) for every visible solid, mirrored copies included."""
    rows = []
    for i, part in enumerate(program["parts"]):
        if part.get("cut"):
            continue
        rows.append((i, box(part)))
        if part.get("mirror") in {"x", "y"}:
            rows.append((i, box(part, part["mirror"])))
    return rows


def islands(program):
    solids = _solids(program)
    parent = {i: i for i, _ in solids}

    def find(i):
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i
    for (i, a), (j, b) in itertools.combinations(solids, 2):
        if i == j or _touch(a, b):
            parent[find(i)] = find(j)
    groups = {}
    for i, _ in solids:
        groups.setdefault(find(i), set()).add(i)
    return sorted(groups.values(), key=lambda g: -sum(math.prod(_extents(program["parts"][k])) for k in g))


def bounds(program):
    boxes = [b for _, b in _solids(program)]
    if not boxes:
        return [0, 0, 0], [0, 0, 0]
    return [min(b[0][i] for b in boxes) for i in range(3)], [max(b[1][i] for b in boxes) for i in range(3)]


def measure(program):
    """Findings with their evidence; every one names the part ids it is about."""
    parts, findings = program["parts"], []
    groups = islands(program)
    for group in groups[1:]:
        findings.append({"id": "island", "parts": sorted(parts[k]["id"] for k in group),
                         "evidence": f"{len(group)} part(s) touch nothing in the main body"})
    for part in parts:
        if not part.get("cut") and min(_extents(part)) < SLIVER:
            findings.append({"id": "sliver", "parts": [part["id"]], "evidence": f"thinnest extent {min(_extents(part)):.4f} m"})
    lo, hi = bounds(program)
    longest = max(hi[i] - lo[i] for i in range(3))
    if longest and not SIZE_RANGE[0] <= longest <= SIZE_RANGE[1]:
        findings.append({"id": "size", "parts": [], "evidence": f"longest side {longest:.3f} m outside {SIZE_RANGE[0]}-{SIZE_RANGE[1]} m"})
    for i, part in enumerate(parts):
        if part.get("cut"):
            target = next((parts[j] for j in range(i - 1, -1, -1) if not parts[j].get("cut")), None)
            if target is None or not _touch(box(part), box(target), 0.0):
                findings.append({"id": "dead_cut", "parts": [part["id"]], "evidence": "the cut misses the part before it"})
        if part.get("mirror") in {"x", "y"}:
            axis = 0 if part["mirror"] == "x" else 1
            a = box(part)
            if a[0][axis] < 0 < a[1][axis] and abs(float(part["location"][axis])) < _extents(part)[axis] / 4:
                findings.append({"id": "mirror_on_plane", "parts": [part["id"]], "evidence": "mirrored across a plane it sits on"})
    seen = {}
    for part in parts:
        key = json.dumps([part["primitive"], [round(float(v), 3) for v in part["size"]], [round(float(v), 3) for v in part["location"]],
                          [round(float(v), 1) for v in part.get("rotation") or (0, 0, 0)], bool(part.get("cut"))])
        if key in seen:
            findings.append({"id": "duplicate", "parts": [part["id"]], "evidence": f"same shape and place as {seen[key]}"})
        seen.setdefault(key, part["id"])
    return findings


# ---- reversible edits: each takes a program copy and a finding, returns the edited copy (or None) ----------------

def _by_id(program, pid):
    return next(p for p in program["parts"] if p["id"] == pid)


def seat_island(program, finding):
    """Move the island the shortest way until it overlaps the main body by 2 mm (along one axis)."""
    groups = islands(program)
    if len(groups) < 2:
        return None
    main = [box(program["parts"][k]) for k in groups[0]]
    ids = set(finding["parts"])
    island = next((g for g in groups[1:] if {program["parts"][k]["id"] for k in g} == ids), None)
    if island is None:
        return None
    mine = [box(program["parts"][k]) for k in island]
    lo = [min(b[0][i] for b in mine) for i in range(3)]
    hi = [max(b[1][i] for b in mine) for i in range(3)]
    best = None
    for b in main:
        for axis in range(3):
            # Gap along this axis (positive: island is above/right of b); only axes where the others already overlap.
            others = [k for k in range(3) if k != axis]
            if not all(lo[k] <= b[1][k] and b[0][k] <= hi[k] for k in others):
                continue
            if lo[axis] > b[1][axis]:
                move = b[1][axis] - lo[axis] - 0.002
            elif hi[axis] < b[0][axis]:
                move = b[0][axis] - hi[axis] + 0.002
            else:
                continue
            if best is None or abs(move) < abs(best[1]):
                best = (axis, move)
    if best is None:
        # No axis-aligned neighbour: move the island's centre toward the nearest main part's centre until it touches.
        target = min(main, key=lambda b: sum(((b[0][i] + b[1][i]) - (lo[i] + hi[i])) ** 2 for i in range(3)))
        delta = [((target[0][i] + target[1][i]) - (lo[i] + hi[i])) / 2 for i in range(3)]
        for k in island:
            loc = program["parts"][k]["location"]
            program["parts"][k]["location"] = [round(float(loc[i]) + delta[i] * 0.5, 5) for i in range(3)]
        return program
    axis, move = best
    for k in island:
        loc = list(program["parts"][k]["location"])
        loc[axis] = round(float(loc[axis]) + move, 5)
        program["parts"][k]["location"] = loc
    return program


def thicken(program, finding):
    part = _by_id(program, finding["parts"][0])
    part["size"] = [max(float(v), SLIVER * 1.5) for v in part["size"]]
    return program


def rescale(program, finding):
    lo, hi = bounds(program)
    longest = max(hi[i] - lo[i] for i in range(3))
    if not longest:
        return None
    target = 1.0 if longest < SIZE_RANGE[0] else SIZE_RANGE[1] * 0.1
    k = target / longest
    for part in program["parts"]:
        part["size"] = [round(float(v) * k, 5) for v in part["size"]]
        part["location"] = [round(float(v) * k, 5) for v in part["location"]]
        if part.get("bevel"):
            part["bevel"] = round(float(part["bevel"]) * k, 5)
    return program


def drop_part(program, finding):
    pid = finding["parts"][0]
    program["parts"] = [p for p in program["parts"] if p["id"] != pid]
    return program if program["parts"] else None


def unmirror(program, finding):
    _by_id(program, finding["parts"][0])["mirror"] = ""
    return program


LADDER = {"island": seat_island, "sliver": thicken, "size": rescale, "dead_cut": drop_part,
          "mirror_on_plane": unmirror, "duplicate": drop_part}


def refine(program, *, steps=40, seconds=20.0, log=print):
    """LAYA's keep-if-better loop on the program. Returns (program, receipt part)."""
    started = time.perf_counter()
    current = copy.deepcopy(program)
    from . import forma, forma_studio
    cl,route_reason = forma_studio.supported(current)
    try:
        geometry = forma.evaluate(cl) if cl else None
    except ValueError as exc:
        geometry,route_reason = None,str(exc)
    start = measure(current)
    findings, history = start, []
    while findings and len(history) < steps and time.perf_counter() - started < seconds:
        progressed = False
        for finding in findings:
            action = LADDER.get(finding["id"])
            if not action:
                continue
            edit_start = time.perf_counter()
            candidate = action(copy.deepcopy(current), finding)
            after = measure(candidate) if candidate else findings
            kept = candidate is not None and len(after) < len(findings)
            candidate_geometry = None
            if candidate and geometry:
                try:
                    candidate_geometry = forma.evaluate(forma_studio.program_cl(candidate),previous=cl)
                except ValueError as exc:
                    candidate_geometry = {"ok":False,"error":str(exc),"findings":[]}
                    kept = False
                before_keys = {(f["predicate"],f["node"]) for f in geometry["findings"]}
                after_keys = {(f["predicate"],f["node"]) for f in candidate_geometry["findings"]}
                kept = kept and not (after_keys-before_keys)
                if kept:
                    geometry = candidate_geometry
                    cl = forma_studio.program_cl(candidate)
            history.append({"geometry":candidate_geometry,"action": action.__name__, "finding": finding["id"], "parts": finding["parts"],
                            "status": "kept" if kept else "reverted", "findings": len(after),
                            "editSeconds": round(time.perf_counter() - edit_start, 6),
                            "at": round(time.perf_counter() - started, 3)})
            log(f"  {'kept' if kept else 'reverted'} {action.__name__} on {finding['id']} {finding['parts']} -> {len(after)} findings")
            if kept:
                current, findings, progressed = candidate, after, True
                break
            if len(history) >= steps:
                break
        if not progressed:
            break
    return current, {"geometry":geometry, "routeReason":route_reason, "start": {"findings": start}, "end": {"findings": findings}, "steps": history,
                     "seconds": round(time.perf_counter() - started, 3)}


def design(prompt, name, style="smooth", given=None):
    """Words to a program once: the caller's own design, else one text-model design call, else the local template."""
    from .. import neyvia_image_studio as studio
    if given:
        program = json.loads(given) if isinstance(given, str) else copy.deepcopy(given)
        program.setdefault("name", name)
        program.setdefault("notes", "caller's design")
        return program, "caller", 0
    program, source = studio._program_from_description(prompt, name, style)
    return program, source, 0 if source in {"template", "override"} else 1


def make(prompt, out, *, name="model", style="smooth", given=None, log=print):
    """prompt -> program (design) -> LAYA refine (no model calls) -> Blender build. Writes receipt.json into out."""
    from .. import neyvia_image_studio as studio
    if missing := studio.blender_missing():  # before a text model is asked for the design
        raise SystemExit(missing)
    out = Path(out)
    out.mkdir(parents=True, exist_ok=True)
    started = time.perf_counter()
    program, source, design_calls = design(prompt, name, style, given)
    program["name"], program["style"] = name, style
    (out / "program-start.json").write_text(json.dumps(program, indent=1), encoding="utf-8")
    log(f"  design from {source} ({len(program['parts'])} parts)")
    refined, laya = refine(program, log=log)
    (out / "program.json").write_text(json.dumps(refined, indent=1), encoding="utf-8")
    from .forma_studio import build
    built = build(refined, out / "build", studio.run_blender)
    model = out / "model.glb"
    model.write_bytes(Path(built["glb"]).read_bytes())
    receipt = {"schema": "neyvia.laya3d-model/1", "kind": "program", "route": "program", "prompt": prompt,
               "provider":built["provider"], "design": {"source": source, "calls": design_calls}, "model": str(model), "preview": built.get("preview"),
               "views": built.get("views"), "turntable": built.get("turntable"), "stats": built.get("stats"),
               "findings": [len(laya["start"]["findings"]), len(laya["end"]["findings"])], "laya": laya,
               "blender": built.get("blender"), "totalSeconds": round(time.perf_counter() - started, 1),
               "modelCalls": 0, "designCalls": design_calls, "imageCalls": 0, "paidCalls": 0,
               "stagesImage": built.get("turntable")}
    (out / "receipt.json").write_text(json.dumps(receipt, indent=1, default=str), encoding="utf-8")
    return receipt


if __name__ == "__main__":
    import argparse
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--prompt", required=True)
    ap.add_argument("--out", required=True, type=Path)
    ap.add_argument("--name", default="model")
    ap.add_argument("--style", default="smooth", choices=("smooth", "lowpoly"))
    ap.add_argument("--design", help="a shape program (JSON text or a .json path) to start from instead of a design call")
    a = ap.parse_args()
    given = a.design
    if given and not given.lstrip().startswith("{"):  # a program itself is no path: a Mac refuses to look up a name that long
        try:
            given = Path(given).read_text(encoding="utf-8")
        except OSError as exc:
            ap.error(f"--design is neither a shape program nor a file that can be read: {exc.strerror or exc}")
    result = make(a.prompt, a.out, name=a.name, style=a.style, given=given)
    print("LAYA 3D:", json.dumps({k: result.get(k) for k in ("kind", "totalSeconds", "model", "findings", "designCalls")}), flush=True)
