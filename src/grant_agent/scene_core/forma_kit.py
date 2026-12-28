"""Translate supported Forge kit geometry to the same literal CL consumed by forge.shape_eval."""

import json
import math

from .forma import Unsupported, choice, ident


def rounded(points, default_radius=0):
    """Sample tangent circular arcs at the kit profile's corners, in its drawing plane."""
    result = []
    for i, point in enumerate(points):
        x, y = point[:2]
        r = point[2] if len(point) == 3 else default_radius
        prev, after = points[i - 1], points[(i + 1) % len(points)]
        a, b = (prev[0] - x, prev[1] - y), (after[0] - x, after[1] - y)
        la, lb = math.hypot(*a), math.hypot(*b)
        if r <= 0 or min(la, lb) < 1e-9:
            result.append([x, y])
            continue
        a, b = [v / la for v in a], [v / lb for v in b]
        angle = math.acos(max(-1, min(1, sum(p * q for p, q in zip(a, b)))))
        if min(angle, math.pi - angle) < 1e-3:
            result.append([x, y])
            continue
        tangent = min(r / math.tan(angle / 2), 0.45 * min(la, lb))
        r = tangent * math.tan(angle / 2)
        cx, cy = (
            x + (a[0] + b[0]) * tangent / (1 + math.cos(angle)),
            y + (a[1] + b[1]) * tangent / (1 + math.cos(angle)),
        )
        start = math.atan2(y + a[1] * tangent - cy, x + a[0] * tangent - cx)
        end = math.atan2(y + b[1] * tangent - cy, x + b[0] * tangent - cx)
        arc = (end - start + math.pi) % (2 * math.pi) - math.pi
        n = max(2, min(12, int(abs(arc) * r / 0.0012) + 1))
        for j in range(n + 1):
            t = start + arc * j / n
            result.append([cx + r * math.cos(t), cy + r * math.sin(t)])
    return result


def kit_program(asset, *, bodies_only=False):
    """Full preview refuses unrepresented operations. Explicit body studies list every omission."""
    lines, omissions = [], set()

    def emit(op, **args):
        lines.append("shape." + op + "(" + json.dumps(args, separators=(",", ":")) + ")")

    for p in asset["parts"]:
        name, kind = ident(p["id"]), p["type"]
        keys = set("id type at offset rot material round details mirror".split())
        if kind == "profile":
            keys.update("depth points view holes fillet top".split())
            view = {"xz": "front", "xy": "top"}[choice(p.get("view", "xz"), ("xz", "xy"))]
            loops = [rounded(loop, p.get("fillet", 0)) for loop in [p["points"], *p.get("holes", [])]]
            emit("extrude", name=name, loops=loops, depth=p["depth"], view=view)
            if p.get("top"):
                # The kit's top silhouette clips the housing across its full height.
                cutter = name + "_top_cutter"
                extent = 2 * (1 + max(abs(v[1]) for v in p["points"]))
                emit("extrude", name=cutter, loops=[rounded(p["top"])], depth=extent, view="top")
                emit("boolean", target=name, operation="INTERSECT", operand=cutter)
        elif kind == "lathe":
            keys.update("profile closed segments axis".split())
            profile = list(p["profile"])
            if p.get("closed"):
                profile.append(profile[0])
            emit("lathe", name=name, profile=profile, sides=p.get("segments", 32))
            axis = choice(p.get("axis", "x"), ("x", "y", "z"))
            if axis != "z":
                emit("rotate", target=name, degrees=([0, 90, 0] if axis == "x" else [-90, 0, 0]))
        elif kind == "block":
            keys.add("size")
            emit("primitive", name=name, kind="box", scale=[v / 2 for v in p["size"]])
        else:
            raise Unsupported("Blender kit part: " + kind)
        if set(p) - keys:
            raise Unsupported("Blender kit fields: " + ", ".join(sorted(set(p) - keys)))
        if p.get("round"):
            # Forge's high-poly bevel is a Blender modifier with angle limits.
            omissions.add("high-poly bevel")
        omissions.update("detail." + d["type"] for d in p.get("details", []))
        if p.get("rot"):
            emit("rotate", target=name, degrees=p["rot"])
        offset = [a + b for a, b in zip(p.get("at", [0] * 3), p.get("offset", [0] * 3))]
        if any(offset):
            emit("move", target=name, by=offset)
        slot = p.get("material")
        if slot:
            m = asset.get("materials", {}).get(slot, {})
            colour = m.get("color", asset.get("palette", {}).get(slot, "#808080")).lstrip("#")
            rgb = [int(colour[i : i + 2], 16) / 255 for i in (0, 2, 4)]
            emit(
                "material",
                target=name,
                slot=slot,
                colour=rgb,
                roughness=m.get("roughness", 0.5),
                metallic=int(m.get("preset") == "metal"),
            )
            omissions.update("material." + k for k in m if k not in {"color", "roughness", "preset"})
            if m.get("preset") not in (None, "metal"):
                omissions.add("preset." + m["preset"])
        if p.get("mirror"):
            emit("reflect_copy", target=name, name=name + "_mirror", axis=p["mirror"])
    if omissions and not bodies_only:
        raise Unsupported(", ".join(sorted(omissions)))
    return "\n".join(lines), sorted(omissions)
