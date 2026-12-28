"""Observe a self-contained glTF binary and review sampled poses without rewriting the asset."""

import hashlib
import json
from pathlib import Path
import struct
import subprocess
import tempfile
import time

import numpy as np
from scipy.spatial.transform import Rotation, Slerp

from ..model_gltf import Model, local_bytes
from ..perception_model import transforms, pose
from ..read_apart import read_apart
from . import forma, normalize, judge
from .gamedev import vocabulary


def embedded(path, *, solid_edit=False):
    if path.suffix.lower() != ".glb":
        raise forma.Unsupported("Forma import requires an embedded GLB")
    data = local_bytes(path, 32 * 1024 * 1024)
    if len(data) < 20 or data[:4] != b"glTF":
        raise ValueError("Invalid GLB")
    length, kind = struct.unpack_from("<II", data, 12)
    if kind != 0x4E4F534A or length > len(data) - 20:
        raise ValueError("Invalid GLB document")
    doc = json.loads(data[20 : 20 + length])
    if solid_edit and (doc.get("skins") or doc.get("animations")):
        raise forma.Unsupported("Solid export cannot preserve a rig or clips. Use asset_review or clip_build for poses.")
    if any("uri" in entry for key in ("images", "buffers") for entry in doc.get(key, [])):
        raise forma.Unsupported("Use a self-contained GLB with embedded resources")
    return data


def self_contained(path, solid_edit):
    """The checks of embedded, inside a reader process: 32 MB of JSON can grow to more than a gigabyte of objects."""
    embedded(Path(path), solid_edit=solid_edit)


def checked_copy(path, target):
    """A GLB for Forma to edit, copied first so that what was checked is what Forma reads."""
    if path.suffix.lower() != ".glb":
        raise forma.Unsupported("Forma import requires an embedded GLB")
    target.write_bytes(local_bytes(path, 32 * 1024 * 1024))
    read_apart("scene_core.forma_asset", "self_contained", str(target), True, lane="models")


def sample(model, clip, t):
    """Sample glTF TRS channels in their declared interpolation, then compose the hierarchy."""
    nodes = [dict(n) for n in model.doc["nodes"]]
    for channel in clip["channels"]:
        target = channel["target"]
        key = target["path"]
        if key not in {"translation", "rotation", "scale"}:
            raise forma.Unsupported("Pose measurements require TRS channels")
        sampler = clip["samplers"][channel["sampler"]]
        xs = model.access(sampler["input"]).reshape(-1)
        ys = model.access(sampler["output"])
        lo = max(0, int(np.searchsorted(xs, t, side="right")) - 1)
        hi = min(len(xs) - 1, lo + 1)
        mode = sampler.get("interpolation", "LINEAR")
        if mode not in {"STEP", "LINEAR", "CUBICSPLINE"}:
            raise forma.Unsupported("Unknown glTF interpolation")
        u = 0 if hi == lo else np.clip((t - xs[lo]) / (xs[hi] - xs[lo]), 0, 1)
        if mode == "CUBICSPLINE":
            span = xs[hi] - xs[lo]
            v = (
                (2 * u**3 - 3 * u * u + 1) * ys[3 * lo + 1]
                + (u**3 - 2 * u * u + u) * span * ys[3 * lo + 2]
                + (-2 * u**3 + 3 * u * u) * ys[3 * hi + 1]
                + (u**3 - u * u) * span * ys[3 * hi]
            )
        elif mode == "STEP" or lo == hi:
            v = ys[lo]
        elif key == "rotation":
            v = Slerp([0, 1], Rotation.from_quat(ys[[lo, hi]]))([u]).as_quat()[0]
        else:
            v = (1 - u) * ys[lo] + u * ys[hi]
        nodes[target["node"]][key] = v
    return transforms(nodes)[2]


def inside(points, triangles):
    """Odd ray crossing for point probes of a closed skinned triangle surface."""
    a, b, c = triangles.transpose(1, 0, 2)
    d = np.array([1.0, 0.3172103, 0.1927483])
    e, f = b - a, c - a
    h = np.cross(d, f)
    det = (e * h).sum(axis=1)
    valid = abs(det) > 1e-10
    inv = np.divide(1, det, out=np.zeros_like(det), where=valid)
    penetrating = []
    for name, p in points.items():
        s = p - a
        u = (s * h).sum(axis=1) * inv
        q = np.cross(s, e)
        v = (q * d).sum(axis=1) * inv
        t = (f * q).sum(axis=1) * inv
        hits = t[valid & (u >= 0) & (v >= 0) & (u + v <= 1) & (t > 1e-6)]
        if len(np.unique(np.round(hits, 7))) % 2:
            penetrating.append(name)
    return penetrating


def body_surface(model, index, world):
    node = model.doc["nodes"][index]
    tris = []
    for prim in model.doc["meshes"][node["mesh"]]["primitives"]:
        if prim.get("mode", 4) != 4:
            raise forma.Unsupported("Body probe requires triangles")
        pos = model.access(prim["attributes"]["POSITION"])
        posed, _ = pose(model, prim, pos, node, world, index)
        indices = model.access(prim["indices"]).reshape(-1) if "indices" in prim else np.arange(len(pos))
        tris.append(posed[indices.reshape(-1, 3)])
    surface = np.concatenate(tris)
    if len(surface) > 100000 or not np.isfinite(surface).all():
        raise ValueError("Body surface exceeds the pose review budget or has unposed vertices")
    _, vid = np.unique(np.round(surface.reshape(-1, 3), 7), axis=0, return_inverse=True)
    faces = vid.reshape(-1, 3)
    edges = np.sort(np.concatenate([faces[:, [0, 1]], faces[:, [1, 2]], faces[:, [2, 0]]]), axis=1)
    if np.any(np.unique(edges, axis=0, return_counts=True)[1] != 2):
        raise forma.Unsupported("Body probe requires a closed mesh node")
    return surface


def motion(model, clip, times, options):
    skins = model.doc.get("skins", [])
    ids = sorted({i for skin in skins for i in skin["joints"]})
    if not ids:
        raise ValueError("Pose review requires skin joints")
    names = {i: model.doc["nodes"][i].get("name", f"node{i}") for i in ids}
    feet, probes = options.get("feet", []), options.get("probes", [])
    for name in [*feet, *probes]:
        if list(names.values()).count(name) != 1:
            raise ValueError("Expected one named skin joint: " + name)
    body = options.get("body")
    indices = [i for i, n in enumerate(model.doc["nodes"]) if n.get("name") == body and "mesh" in n]
    if (probes or body) and (len(indices) != 1 or not probes):
        raise ValueError("Specify a single named body mesh and probe joints together")
    rows, previous = [], None
    for t in times:
        world = sample(model, clip, t)
        pos = {i: world[i][:3, 3] for i in ids}
        facts = {"seconds": t}
        if previous is not None:
            deltas = {i: float(np.linalg.norm(pos[i] - previous[i])) for i in ids}
            top = max(ids, key=deltas.get)
            facts.update(maxJointDeltaM=deltas[top], joint=names[top])
            if "maxPoseDelta" in options:
                facts["poseJump"] = deltas[top] > options["maxPoseDelta"]
            if feet:
                # A planted interval needs both samples inside the declared world-Y contact band.
                band = options.get("contactHeight", 0.06)
                travel = np.asarray(options.get("rootVelocityXZ", [0.0, 0.0]), dtype=float) * (
                    t - previous_time
                )
                slide = {
                    names[i]: float(np.linalg.norm((pos[i] - previous[i])[[0, 2]] + travel))
                    for i in ids
                    if names[i] in feet and max(pos[i][1], previous[i][1]) <= band
                }
                facts["plantedSlideM"] = slide
                if slide:
                    facts["footSliding"] = any(
                        x > options.get("slideTolerance", 0.02) for x in slide.values()
                    )
        if probes:
            hit = inside(
                {names[i]: p for i, p in pos.items() if names[i] in probes},
                body_surface(model, indices[0], world),
            )
            facts.update(insideBody=hit, bodyClipping=bool(hit))
        rows.append({"id": "pose:" + str(t), "kind": "pose", "measurements": facts})
        previous, previous_time = pos, t
    return rows


def poses(path, options, clip_name, times):
    """The clips of a self-contained GLB and what its sampled poses measure. Inside a reader process: a small file can
    ask for minutes of work here, and nobody vouches for it."""
    path = Path(path)
    embedded(path)
    model = Model(path, path.parent)
    clips = {a.get("name", f"animation{i}"): a for i, a in enumerate(model.doc.get("animations", []))}
    if clip_name and clip_name not in clips:
        raise ValueError("Unknown clip: " + str(clip_name))
    if clip_name:
        duration = max(float(model.access(s["input"]).max()) for s in clips[clip_name]["samplers"])
        if times[-1] > duration + 1e-6:
            raise ValueError(f"Clip ends at {duration:g} seconds")
    return {"clips": list(clips), "rows": motion(model, clips[clip_name], times, options) if clip_name else []}


def write_packed(path, workspace, target):
    """packed_gltf as a file, inside a reader process."""
    Path(target).write_bytes(packed_gltf(Path(path), Path(workspace)))


def forma_program():
    exe = forma.binary()
    if not exe:
        raise FileNotFoundError("Set FORMA_BIN to the Forma CLI or add forma to PATH")
    return exe


def review(path, options=None, out=None):
    """Static review with optional named clip, sampled times and new output directory."""
    started = time.perf_counter()
    options = options or {}
    unknown = set(options) - {
        "clip",
        "times",
        "body",
        "probes",
        "feet",
        "contactHeight",
        "slideTolerance",
        "maxPoseDelta",
        "rootVelocityXZ",
    }
    if unknown:
        raise ValueError("Unknown pose options: " + ", ".join(sorted(unknown)))
    if "rootVelocityXZ" in options:
        forma.vector(options["rootVelocityXZ"], 2)
    for k in ("contactHeight", "slideTolerance", "maxPoseDelta"):
        if k in options:
            forma.number(options[k])
    exe = forma_program()
    path = Path(path).resolve()
    if path.suffix.lower() != ".glb":
        raise forma.Unsupported("Forma import requires an embedded GLB")
    data = local_bytes(path, 32 * 1024 * 1024)
    if out:
        out = Path(out).resolve()
        if out.exists():
            raise ValueError("Choose a new output directory")
        out.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=out.parent if out else None) as temp:
        temp = Path(temp)
        asset = temp / "input.glb"
        asset.write_bytes(data)
        clip_name = options.get("clip")
        times = options.get("times") or [0.0]
        if (
            not isinstance(times, list)
            or not 1 <= len(times) <= 16
            or any(type(t) not in (int, float) or not np.isfinite(t) or t < 0 for t in times)
            or times != sorted(set(times))
        ):
            raise ValueError("Provide 1..16 increasing nonnegative sample times")
        if (times != [0.0] or any(options.get(k) for k in ("body", "feet", "probes"))) and not clip_name:
            raise ValueError("Pose samples require a named clip")
        found = read_apart("scene_core.forma_asset", "poses", str(asset), options, clip_name, times, lane="models")
        clips, rows = found["clips"], found["rows"]
        stage = temp / "review"
        stage.mkdir()
        images = []
        for i, t in enumerate(times if out else [0.0]):
            argv = [exe, "eval", "--no-strict", "--json", "--clip-list"]
            if out:
                frame = stage / f"pose-{i}.png"
                argv += [
                    "--render",
                    str(frame),
                    "--camera",
                    "ortho",
                    "--yaw",
                    "38",
                    "--pitch",
                    "17",
                    "--size",
                    "512",
                    "--parts",
                    "asset",
                ]
                if clip_name:
                    argv += ["--clip", clip_name, "--time", str(t)]
            raw = subprocess.run(
                [*argv, "-"],
                input='asset = load("input.glb")',
                cwd=temp,
                timeout=45,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
                capture_output=True,
                encoding="utf-8",
            )
            # Open game meshes often fail solid invariants. Preserve their diagnostics.
            result = next((json.loads(s) for s in raw.stdout.splitlines() if s.startswith("{")), {})
            if "asset" not in result.get("parts", {}) or (out and not frame.is_file()):
                raise ValueError("Forma import failed: " + str(result.get("error") or raw.stderr)[-500:])
            if out:
                images.append(frame.name)
                rows.append(forma.render_node(frame, f"frame:{i}"))
            if i == 0:
                rows[:0] = forma.observe(("", {}, [], {}), result)
                status = {
                    "solidInvariants": result["ok"],
                    "warnings": result["warnings"],
                    "kernelMs": result["elapsed_ms"],
                }
        scene = normalize("forma", {"surface": "imported-glb", "nodes": rows})
        verdict = judge(scene, vocabulary("forma"), record=False)
        answer = {
            "ok": True,
            "route": "forma",
            "sourceSha256": hashlib.sha256(data).hexdigest(),
            "clips": clips,
            "clip": clip_name,
            "samples": times if clip_name else [],
            "findings": verdict["findings"],
            "nodes": rows,
            "frames": images,
            "elapsedMs": round(1000 * (time.perf_counter() - started), 2),
            **status,
        }
        if out:
            answer["out"] = str(out)
            answer["files"] = {
                name: hashlib.sha256((stage / name).read_bytes()).hexdigest() for name in images
            }
            (stage / "receipt.json").write_text(json.dumps(answer, indent=2), encoding="utf-8")
            stage.rename(out)
        return answer


def packed_gltf(path, workspace):
    """Embed bounded glTF resources for the CLI, preserving accessor and image indices."""
    model = Model(path, workspace)
    doc = model.doc
    buffer = bytearray()

    def append(blob):
        buffer.extend(b"\0" * ((-len(buffer)) % 4))
        start = len(buffer)
        if start + len(blob) > 32 * 1024 * 1024:
            raise ValueError("Packed glTF exceeds 32 MB")
        buffer.extend(blob)
        return start

    offsets = [append(blob) for blob in model.buffers]
    views = doc.setdefault("bufferViews", [])
    for view in views:
        view["byteOffset"] = offsets[view["buffer"]] + view.get("byteOffset", 0)
        view["buffer"] = 0
    for image in doc.get("images", []):
        if "uri" in image:
            uri = image.pop("uri")
            data = model.resource(uri)
            if data.startswith(b"\x89PNG"):
                mime = "image/png"
            elif data.startswith(b"\xff\xd8"):
                mime = "image/jpeg"
            else:
                raise forma.Unsupported("Image codec requires Blender")
            image.update(bufferView=len(views), mimeType=mime)
            views.append({"buffer": 0, "byteOffset": append(data), "byteLength": len(data)})
    doc["buffers"] = [{"byteLength": len(buffer)}]
    buffer.extend(b"\0" * ((-len(buffer)) % 4))
    desc = json.dumps(doc, separators=(",", ":")).encode()
    desc += b" " * ((-len(desc)) % 4)
    return (
        struct.pack("<4sIIII", b"glTF", 2, 28 + len(desc) + len(buffer), len(desc), 0x4E4F534A)
        + desc
        + struct.pack("<II", len(buffer), 0x004E4942)
        + buffer
    )


def optional_review(path, workspace=None):
    try:
        path = Path(path)
        if path.suffix.lower() == ".gltf":
            forma_program()
            with tempfile.TemporaryDirectory() as temp:
                packed = Path(temp) / "packed.glb"
                read_apart("scene_core.forma_asset", "write_packed", str(path), str(workspace or path.parent), str(packed), lane="models")
                result = review(packed)
                result["packedSha256"] = result["sourceSha256"]
                result["sourceSha256"] = hashlib.sha256(path.read_bytes()).hexdigest()
                return result
        return review(path)
    except (
        ValueError,
        OSError,
        KeyError,
        IndexError,
        TypeError,
        OverflowError,
        struct.error,
        subprocess.TimeoutExpired,
    ) as exc:
        return {"ok": False, "route": "forma", "reason": str(exc)}
