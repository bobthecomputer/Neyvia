"""Select the solid modeller for Image Studio and Forge's prompt/program route."""

import json
import subprocess
import shutil
from pathlib import Path

from PIL import Image

from . import forma


def program_cl(design):
    lines = []

    def emit(op, **a):
        lines.append("shape." + op + "(" + json.dumps(a, separators=(",", ":")) + ")")

    previous = None
    for part in design["parts"]:
        try:
            name = forma.ident(part["id"])
        except ValueError as exc:
            raise forma.Unsupported("Part names must be preserved by Blender") from exc
        kind = {"cube": "box", "sphere": "sphere", "cone": "cone", "cylinder": "cylinder"}.get(
            part["primitive"]
        )
        if not kind or part.get("texture") or part.get("image"):
            raise forma.Unsupported("Blender primitive, image or texture required")
        # Blender mirrors around scene origin before booleans. A mirrored cutter
        # needs both operands in its selection, which this translation cannot represent.
        if part.get("cut") and part.get("mirror"):
            raise forma.Unsupported("Mirrored cutter requires Blender")
        segs = max(3, min(96, int(part.get("segments") or 32)))
        if kind == "sphere" and segs != 32:
            raise forma.Unsupported("Requested sphere tessellation requires Blender")
        colour = part.get("color") or [0.7] * 3
        emit(
            "primitive",
            name=name,
            kind=kind,
            scale=[max(0.0005, v) / 2 for v in part["size"]],
            segments=segs,
            colour=[v / 12.92 if v <= 0.04045 else ((v + 0.055) / 1.055) ** 2.4 for v in colour],
        )
        if part.get("bevel"):
            emit(
                "bevel",
                target=name,
                width=part["bevel"],
                edges="sharp",
                segments=1 if design.get("style") == "lowpoly" else 3,
            )
        if part.get("smooth") and design.get("style") != "lowpoly":
            emit("shade_smooth", target=name)
        if any(part.get("rotation", [])):
            emit("rotate", target=name, degrees=part["rotation"])
        if any(part.get("location", [])):
            emit("move", target=name, by=part["location"])
        if part.get("mirror"):
            emit("reflect_copy", target=name, name=name + "_mirror", axis=part["mirror"])
        if part.get("cut") and previous:
            emit("boolean", target=previous, operand=name, operation="DIFFERENCE")
        else:
            previous = name
    return "\n".join(lines)


def supported(design):
    if not forma.binary():
        return None, "Set FORMA_BIN to the Forma CLI or add forma to PATH"
    try:
        program = design["cl"] if "cl" in design else program_cl(design)
        forma.compile_program(program)
    except forma.Unsupported as exc:
        return None, str(exc)
    return program, None


def build(design, out_dir, blender):
    program, reason = supported(design)
    if program is None:
        receipt = blender(design, out_dir)
        receipt.update(provider="blender", routeReason=reason)
        return receipt
    out_dir = Path(out_dir)
    # Studio promises a thumbnail and four views. Ordinary CL edits only evaluate.
    out_dir.mkdir(parents=True, exist_ok=True)
    from tempfile import mkdtemp

    folder = Path(mkdtemp(prefix="forma-", dir=out_dir))
    try:
        if "cl" not in design:
            measured = forma.evaluate(program)
            solids = [n for n in measured["nodes"] if n["kind"] == "solid"]
            lows = [min(n["measurements"]["bounds"][0][j] for n in solids) for j in range(3)]
            highs = [max(n["measurements"]["bounds"][1][j] for n in solids) for j in range(3)]
            delta = [-(lows[0] + highs[0]) / 2, -(lows[1] + highs[1]) / 2, -lows[2]]
            for n in solids:
                program += "\nshape.move(" + json.dumps({"target": n["id"], "by": delta}) + ")"
        rc = forma.evaluate(program, directory=folder, render=True)
        compiled = forma.compile_program(program)
        views = []
        sheet = Image.new("RGB", (4 * 640, 640))
        for i, yaw in enumerate([0, 90, 180, 270]):
            name = f"view-{i}.png"
            forma.kernel(compiled, folder, True, camera=(yaw, 12), frame=name, export=False)
            with Image.open(folder / name) as image:
                sheet.paste(image, (640 * i, 0))
            views.append(str(folder / name))
            rc["nodes"].append(forma.render_node(folder / name, f"camera:{yaw}"))
        sheet.save(folder / "turntable.png")
        review = forma.normalize("forma", {"surface": "studio-turntable", "nodes": rc["nodes"]})
        rc["findings"] = forma.judge(review, forma.vocabulary("forma"), record=False)["findings"]
        facts = [n["measurements"] for n in rc["nodes"] if n["kind"] == "solid"]
        stats = {k: sum(p[k] for p in facts) for k in ("faces", "vertices", "triangles", "nonManifold")}
        stats["nonManifoldEdges"] = stats.pop("nonManifold")
        stats["bounds"] = {
            axis: max(p["bounds"][1][j] for p in facts) - min(p["bounds"][0][j] for p in facts)
            for j, axis in enumerate("xyz")
        }
        from ..model_gltf import Model

        model = Model(folder / "model.glb", folder)
        stats["materials"] = len(model.doc.get("materials", []))
        stats["uv"] = all(
            "TEXCOORD_0" in p["attributes"] for mesh in model.doc["meshes"] for p in mesh["primitives"]
        )
        obj = folder / "model.obj"
        subprocess.run(
            [forma.binary(), "eval", "--no-strict", "--out", str(obj.resolve()), "-"],
            input='asset = load("model.glb")',
            cwd=folder,
            capture_output=True,
            encoding="utf-8",
            timeout=45,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        receipt = {
            "schema": "neyvia.model3d.v1",
            "provider": "forma",
            "name": design.get("name"),
            "style": design.get("style"),
            "glb": str(folder / "model.glb"),
            "preview": str(folder / "view.png"),
            "obj": str(obj) if obj.is_file() else None,
            "views": views,
            "turntable": str(folder / "turntable.png"),
            "stats": stats,
            "geometry": rc,
        }
        (out_dir / "receipt.json").write_text(json.dumps(receipt, indent=2), encoding="utf-8")
        return receipt
    except ValueError as exc:
        shutil.rmtree(folder)
        if "cl" in design:
            raise
        receipt = blender(design, out_dir)
        receipt.update(provider="blender", routeReason=str(exc))
        return receipt
    except Exception:
        shutil.rmtree(folder)
        raise
